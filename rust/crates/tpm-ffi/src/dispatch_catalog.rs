#![forbid(unsafe_code)]

//! Canonical 21-agent catalog, default configuration, and 16-source filter metadata
//! served over `tpm_runtime_dispatch_json` (`"get_agent_catalog"`, `DC-8`, `D4-P2-10`).
//!
//! Strictly ZERO new C-ABI exports (`TPM_FFI_ABI_VERSION == 2`).

use tpm_core::__serde::Serialize;
use tpm_core::agent::catalog::all_catalog_entries;
use tpm_core::agent::install_scan::hookup_cli_id_for_agent;
use tpm_core::agent::version_endpoints::{endpoint_spec_for, EndpointClass};
use tpm_core::hook::install::{CLOSED_SOURCE_IDE_AGENTS, HOOK_INSTALL_TARGET_IDS};
use tpm_core::hookup::batch::BATCH_CLI_ORDER;
use tpm_core::runtime::state_m3::TOKEN_SOURCES;
use tpm_core::runtime::DEFAULT_ISLAND_SHOW_IDLE;
use tpm_core::schema::agents::{
    AGENT_CATALOG_VERSION, AGENT_CATALOG_VERSION_V3, DEFAULT_ENABLED_AGENTS,
};

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentCatalogItemDto<'a> {
    agent_id: &'a str,
    label: &'a str,
    short_label: &'a str,
    brand_icon: &'a str,
    sf_symbol: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    hookup_cli_id: Option<&'a str>,
    is_local_only: bool,
    is_deferred: bool,
    hook_supported: bool,
    is_closed_source_ide: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    default_update_command: Option<&'a str>,
    #[serde(skip_serializing_if = "Option::is_none")]
    default_release_url: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentDefaultsDto<'a> {
    enabled: bool,
    show_floating_island: bool,
    show_on_card: bool,
    island_show_idle: bool,
    monitor_orca_sessions: bool,
    catalog_version: u32,
    catalog_version_v3: u32,
    enabled_agents: &'a [&'a str],
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct TokenSourceDto<'a> {
    id: &'a str,
    label: &'a str,
}

#[derive(Serialize)]
#[serde(crate = "tpm_core::__serde")]
struct AgentCatalogResponseDto<'a> {
    ok: bool,
    agents: Vec<AgentCatalogItemDto<'a>>,
    defaults: AgentDefaultsDto<'a>,
    closed_source_ide_agents: &'a [&'a str],
    hook_install_target_ids: &'a [&'a str],
    batch_cli_order: &'a [&'a str],
    token_sources: Vec<TokenSourceDto<'a>>,
}

pub(crate) fn handle_get_agent_catalog() -> String {
    let agents = all_catalog_entries()
        .map(|entry| {
            let ep = endpoint_spec_for(entry.agent_id);
            let (is_local_only, is_deferred, update_cmd, release_url) = match ep {
                Some(spec) => (
                    spec.class == EndpointClass::LocalOnly,
                    spec.class == EndpointClass::Deferred,
                    spec.update_command,
                    spec.release_url,
                ),
                None => (false, false, None, None),
            };
            AgentCatalogItemDto {
                agent_id: entry.agent_id,
                label: entry.label,
                short_label: entry.short_label,
                brand_icon: entry.brand_icon,
                sf_symbol: entry.sf_symbol,
                hookup_cli_id: hookup_cli_id_for_agent(entry.agent_id),
                is_local_only,
                is_deferred,
                hook_supported: HOOK_INSTALL_TARGET_IDS.contains(&entry.agent_id),
                is_closed_source_ide: CLOSED_SOURCE_IDE_AGENTS.contains(&entry.agent_id),
                default_update_command: update_cmd,
                default_release_url: release_url,
            }
        })
        .collect();
    let token_sources = TOKEN_SOURCES
        .iter()
        .map(|&(id, label)| TokenSourceDto { id, label })
        .collect();
    let dto = AgentCatalogResponseDto {
        ok: true,
        agents,
        defaults: AgentDefaultsDto {
            enabled: true,
            show_floating_island: true,
            show_on_card: true,
            island_show_idle: DEFAULT_ISLAND_SHOW_IDLE,
            monitor_orca_sessions: true,
            catalog_version: AGENT_CATALOG_VERSION,
            catalog_version_v3: AGENT_CATALOG_VERSION_V3,
            enabled_agents: DEFAULT_ENABLED_AGENTS,
        },
        closed_source_ide_agents: CLOSED_SOURCE_IDE_AGENTS,
        hook_install_target_ids: HOOK_INSTALL_TARGET_IDS,
        batch_cli_order: BATCH_CLI_ORDER,
        token_sources,
    };
    serde_json::to_string(&dto)
        .unwrap_or_else(|_| r#"{"ok":false,"error_zh":"序列化 Agent 目录失败"}"#.to_string())
}
