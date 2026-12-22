#![forbid(unsafe_code)]

pub mod agents;
pub mod config;
pub mod hookup;
pub mod metered;
pub mod metered_ledger;

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use serde::Serialize;
use serde_json::{Map, Value};

use crate::atomic_io::atomic_write_json;
use crate::error::CoreResult;

pub use agents::{AgentPreferences, AgentsFile, CustomAgentSpec, AGENT_CATALOG_VERSION};
pub use config::{
    AlertSettings, AppearancePreferences, ConfigFile, PlanAccountConfig, Settings, WidgetFile,
    WidgetPreferences, WindowGeometry, SCHEMA_VERSION,
};
pub use hookup::{
    ClaudePrefsFile, ClaudeProviderPrefs, CodexPrefsFile, CodexProviderPrefs, GenericHookupPrefs,
    HistoryRow, HookupPrefsFile, ModelCatalogEntry, ModelCatalogUrlBucket, ModelsCacheFile,
    QuotaSource, QuotaWindow, SnapshotFile, UsageSnapshot,
};
pub use metered::{
    FxConversionConfig, HermesCursorEntry, JsonlCursorEntry, LogCursorsFile, MeteredAccountConfig,
    MeteredLogReaderConfig, MeteredPreferences, MeteredPricingFile, MeteredProxyConfig,
    ModelPriceRule, SqliteCursorEntry, METERED_SCHEMA_VERSION,
};
pub use metered_ledger::{
    MeteredBalance, MeteredLedgerEvent, OfficialBillsFile, OfficialDailyBill, PointsBalance,
    TokenUsageBreakdown, METERED_LEDGER_VERSION,
};

/// Collect all unknown JSON object keys not present in `known_keys` for forward-compatible roundtrips.
pub(crate) fn collect_extra_fields(
    obj: &Map<String, Value>,
    known_keys: &[&str],
) -> BTreeMap<String, Value> {
    obj.iter()
        .filter(|(k, _)| !known_keys.contains(&k.as_str()))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect()
}

/// Read a JSON file into `Option<Value>` (`Ok(None)` when absent).
pub fn read_json_value(path: &Path) -> CoreResult<Option<Value>> {
    match fs::read_to_string(path) {
        Ok(text) => Ok(Some(serde_json::from_str(&text)?)),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(err) => Err(err.into()),
    }
}

/// Atomically persist any serializable schema document with pretty formatting and trailing LF.
pub fn write_schema_json<T: Serialize>(path: &Path, doc: &T, fsync: bool) -> CoreResult<()> {
    atomic_write_json(path, doc, fsync)
}
