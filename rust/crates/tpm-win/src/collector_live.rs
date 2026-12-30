#![forbid(unsafe_code)]

//! Thin Windows re-export shim delegating live polling helpers to `tpm_core::runtime::collector_live`.
//! Preserves `SpiProcessRow`-typed adapter wrappers for Windows callers and `gate_r10c_tests.rs`.

#[cfg(test)]
pub use tpm_core::runtime::collector_live::normalize_exe_stem;
pub use tpm_core::runtime::collector_live::{
    query_codex_with_rpc, sanitized_codex_error, validate_plan_base_url, DynHttpTransport,
    ANTIGRAVITY_EXES,
};

#[cfg(test)]
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;

use chrono::{DateTime, Utc};
use tpm_core::http::HttpTransport;
#[cfg(test)]
use tpm_core::providers::antigravity::LocalServerEndpoint;
use tpm_core::providers::models::{ProviderResult, UsageSnapshot};
use tpm_core::runtime::collector_local_providers::LocalProviderAccountCache;
use tpm_core::runtime::proc_platform::ProcessRow;
use tpm_core::sys_win::process_spi::SpiProcessRow;

fn to_rows(spi_rows: &[SpiProcessRow]) -> Vec<ProcessRow> {
    spi_rows.iter().map(ProcessRow::from).collect()
}

pub(crate) fn has_live_antigravity_process(rows: &[SpiProcessRow]) -> bool {
    tpm_core::runtime::collector_live::has_live_antigravity_process(&to_rows(rows))
}

pub(crate) fn query_antigravity_with_cli<T: HttpTransport>(
    transport: T,
    spi_rows: &[SpiProcessRow],
    plan_scope: &str,
    cache: Option<&mut LocalProviderAccountCache>,
    stop_flag: &AtomicBool,
    now: DateTime<Utc>,
    cli_query: impl FnOnce(DateTime<Utc>) -> ProviderResult<UsageSnapshot>,
) -> ProviderResult<UsageSnapshot> {
    tpm_core::runtime::collector_live::query_antigravity_with_cli(
        transport,
        &to_rows(spi_rows),
        plan_scope,
        cache,
        stop_flag,
        now,
        cli_query,
    )
}

#[cfg(test)]
pub(crate) struct SliceAntigravityDiscovery<'a> {
    rows: Vec<ProcessRow>,
    cached_endpoint: Option<&'a LocalServerEndpoint>,
}

#[cfg(test)]
impl<'a> SliceAntigravityDiscovery<'a> {
    pub(crate) fn new(rows: &'a [SpiProcessRow]) -> Self {
        Self {
            rows: to_rows(rows),
            cached_endpoint: None,
        }
    }

    pub(crate) fn discover_with_ports(
        &self,
        daemon_dirs: &[PathBuf],
        port_lookup: impl Fn(u32) -> Vec<u16>,
    ) -> Vec<LocalServerEndpoint> {
        tpm_core::runtime::collector_live::SliceAntigravityDiscovery::with_cached(
            &self.rows,
            self.cached_endpoint,
        )
        .discover_with_ports(daemon_dirs, port_lookup)
    }
}
