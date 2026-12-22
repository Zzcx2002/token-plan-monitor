#![forbid(unsafe_code)]

//! 4-CLI comment-preserving configuration hookup writers (Claude Code, Codex CLI,
//! Hermes Agent, OpenClaw), target specifications, and direct/proxy preset derivation.

pub mod claude_code;
pub mod codex_cli;
pub mod codex_toml;
pub mod hermes_cli;
pub mod hermes_yaml;
pub mod openclaw_cli;
pub mod openclaw_io;
pub mod presets;
pub mod targets;
pub mod url_util;

#[cfg(test)]
mod tests;
