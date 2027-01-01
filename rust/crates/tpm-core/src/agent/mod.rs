#![forbid(unsafe_code)]

//! Local AI agent catalog, process detection, Orca read-only discovery & fusion,
//! activity FSM, conversation-scoped grouping, and notification evaluation.
//!
//! All modules under `tpm-core::agent` strictly enforce `#![forbid(unsafe_code)]`.

mod activity_carry;
pub mod activity_fsm;
pub mod catalog;
mod custom_reconcile;
pub mod detector;
pub(crate) mod detector_r12b;
mod detector_rules;
mod detector_tokens;
pub mod grouping;
mod grouping_format;
pub mod install_scan;
mod install_scan_probes;
pub mod log_watchers;
pub mod models;
pub mod notifications;
pub mod orca_discovery;
pub mod orca_discovery_parse;
pub mod orca_fusion;
pub mod orca_orchestration;
pub mod orca_profile;
pub mod orca_remote;
pub mod orca_sqlite;
pub mod version_check;
pub mod version_cmp;
pub mod version_endpoints;

#[cfg(test)]
mod install_scan_tests;
#[cfg(test)]
mod tests;
#[cfg(test)]
mod tests_custom_agents;
#[cfg(test)]
mod tests_r12b;
#[cfg(test)]
mod version_check_tests;

pub use activity_fsm::{
    merge_agent_signals, MergeConfig, PIDLESS_COMPLETED_PROC_COOLDOWN_SECONDS,
    POST_HOOK_FLUSH_SKEW_SECONDS,
};
pub use catalog::{
    agent_brand_icon_id, agent_display_label, agent_sf_symbol, all_catalog_entries,
    catalog_entry_for, format_custom_patterns, parse_custom_patterns, sanitize_detail, sanitize_id,
    AgentCatalogEntry, AGENT_CATALOG, AGENT_CATALOG_V3_EXTRA,
};
pub use custom_reconcile::{reconcile_custom_agents_csv, reconcile_incoming_custom_agents};
pub use detector::{
    candidate_exes_for, candidate_markers_for, match_process, normalize_exe_name,
    split_cmdline_tokens, MatchResult, ProcessActivityTracker, ProcessSample,
};
pub use grouping::{
    agent_summary_pill, format_elapsed, group_agent_sessions, session_status_text, source_label,
    subagent_display_role, visible_hud_sessions, AgentTreeGroup, PHASE_LABELS, PHASE_TONE_ROLES,
    SOURCE_LABELS,
};
pub use models::{
    phase_priority, AgentActivitySnapshot, AgentNotificationEvent, AgentSession, ACTIVE_PHASES,
    AGENT_PHASES, REMOTE_SESSION_KEY_PREFIX,
};
pub use notifications::{evaluate_agent_notifications, id_matches};
pub use orca_discovery::{
    effective_activity_ms, OrcaDiscoveredRoots, OrcaDiscoveryCache, OrcaLiveActivity,
    OrcaSessionIndex, OrcaSessionInfo, ORCA_OPEN_WITHOUT_WORK_MAX_SECS,
};
pub use orca_fusion::{
    merge_orca_sessions, resolve_authoritative_orca_parent, OrcaParentResolution,
};
pub use orca_orchestration::{
    strip_orca_session_prefix, OrcaBotRequestMeta, OrcaDelegationLink, OrcaDispatchRecord,
    OrcaOrchestrationCache, OrcaOrchestrationSnapshot, ORCA_DISPATCH_STALE_SECS,
};
pub use orca_profile::{
    load_profile_workspace_maps, load_profile_workspace_maps_with_bots, read_active_profile_id,
    OrcaProfileMaps,
};
pub use orca_sqlite::{
    extract_account_home, extract_lease_meta, extract_native_ids, extract_workspace_info,
    norm_path_key, normalize_orca_provider, sanitize_label, timestamp_from_raw,
    timestamp_ms_from_raw, LeaseMeta,
};

pub use crate::schema::agents::{
    AgentPreferences, CustomAgentSpec, AGENT_CATALOG_VERSION, AGENT_CATALOG_VERSION_V3,
    DEFAULT_ENABLED_AGENTS, V2_AUTO_ENABLED_AGENTS, V3_AUTO_ENABLED_AGENTS,
};
pub use orca_remote::{
    sanitize_remote_host, try_load_remote_dispatches_on_conn, OrcaRemoteDispatchRecord,
    ORCA_REMOTE_STALE_SECS,
};
