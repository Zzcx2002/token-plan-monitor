#![forbid(unsafe_code)]

//! 5-CLI comment-preserving configuration hookup writers (Claude Code, Codex CLI,
//! Hermes Agent, OpenClaw, OpenCode), target specifications, and direct/proxy preset derivation.

pub mod batch;
pub(crate) mod batch_exec;
pub(crate) mod batch_rollback;
pub mod catalog;
pub(crate) mod catalog_cache;
pub(crate) mod catalog_endpoint;
pub(crate) mod catalog_http;
pub mod catalog_parse;
pub mod catalog_pinned;
pub mod claude_code;
pub mod claude_restore;
pub mod codex_cli;
pub mod codex_toml;
pub mod diff_preview;
pub mod hermes_cli;
pub mod hermes_yaml;
pub mod kimi_cli;
pub mod matrix;
pub use matrix::scope_slug_for_kind;
pub(crate) mod matrix_table;
pub(crate) mod matrix_url;
pub mod minimax_cli;
pub mod openclaw_cli;
pub mod openclaw_io;
pub mod opencode_cli;
pub mod prefs;
pub mod presets;
pub mod probe;
pub mod probe_auth;
pub mod qwen_cli;
pub mod resolve_context;
pub mod targets;
pub mod url_util;
pub mod zcode_cli;
pub mod zcode_probe;

#[cfg(test)]
mod tests;
#[cfg(test)]
mod tests_batch_restore;
#[cfg(test)]
mod tests_catalog;
#[cfg(test)]
mod tests_matrix;
#[cfg(test)]
mod tests_opencode;
#[cfg(test)]
mod tests_r10b_hookup;
#[cfg(test)]
mod tests_r10b_pict;
#[cfg(test)]
mod tests_r10b_pict_cases;
#[cfg(test)]
mod tests_r8_2_batch;
#[cfg(test)]
mod tests_r8_regression;
#[cfg(test)]
mod tests_wave_h1;
#[cfg(test)]
mod tests_wave_h2;
