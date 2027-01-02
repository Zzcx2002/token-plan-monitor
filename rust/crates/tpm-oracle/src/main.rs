#![forbid(unsafe_code)]

//! Black-box JSON Oracle CLI for cross-language Python <-> Rust verification.

mod suite1;
mod suite2;
mod suite2_readers;
mod suite3;
mod suite4;
mod suite4_orca;
mod suite5;
mod suite6;

use std::env;
use std::fs;
use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::process::ExitCode;

use serde_json::{json, Value};
use tpm_core::decimal::{decimal_to_str, parse_decimal_str, quantize_cost_6dp, quantize_fx_2dp};
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::instance::{InstanceNames, SingleInstance};
use tpm_core::ledger::MeteredLedger;
use tpm_core::paths::{canonical_scope_path, scope_hash};
use tpm_core::schema::agents::AgentsFile;
use tpm_core::schema::config::{
    parse_window_geometry, AppearancePreferences, ConfigFile, WidgetFile,
};
use tpm_core::schema::hookup::{
    ClaudePrefsFile, CodexPrefsFile, HistoryRow, HookupPrefsFile, ModelsCacheFile, SnapshotFile,
};
use tpm_core::schema::metered::{
    LogCursorsFile, MeteredLedgerEvent, MeteredPreferences, MeteredPricingFile, OfficialBillsFile,
};
use tpm_core::vault::KEYRING_SERVICE;

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    match dispatch(&args) {
        Ok(value) => match serde_json::to_string(&value) {
            Ok(text) => {
                println!("{text}");
                ExitCode::SUCCESS
            }
            Err(err) => {
                eprintln!("json serialize error: {err}");
                ExitCode::FAILURE
            }
        },
        Err(err) => {
            eprintln!("error: {err}");
            ExitCode::FAILURE
        }
    }
}

fn dispatch(args: &[String]) -> CoreResult<Value> {
    let cmd = args.first().map(String::as_str).unwrap_or("");
    let rest = if args.len() > 1 { &args[1..] } else { &[] };
    match cmd {
        "scope-hash" => cmd_scope_hash(rest),
        "decimal" => cmd_decimal(rest),
        "schema-roundtrip" => cmd_schema_roundtrip(rest),
        "ledger-migrate" => cmd_ledger_migrate(rest),
        "wincred-roundtrip" => cmd_wincred_roundtrip(rest),
        "instance-interop" => cmd_instance_interop(rest),
        "suite1-provider" => cmd_suite1_provider(rest),
        "suite2-metered-readers" => cmd_suite2_metered_readers(rest),
        "suite3-reconciler-stats" => cmd_suite3_reconciler_stats(rest),
        "suite4-agents-orca" => cmd_suite4_agents_orca(rest),
        "suite5-hookup" => cmd_suite5_hookup(rest),
        "suite6-proxy" => suite6::cmd_suite6_proxy(rest),
        _ => Err(CoreError::Validation(
            "usage: tpm-oracle <scope-hash|decimal|schema-roundtrip|ledger-migrate|wincred-roundtrip|instance-interop|suite1-provider|suite2-metered-readers|suite3-reconciler-stats|suite4-agents-orca|suite5-hookup|suite6-proxy> ..."
                .to_string(),
        )),
    }
}

fn flag_value(args: &[String], name: &str) -> Option<String> {
    for (idx, arg) in args.iter().enumerate() {
        if arg == name {
            return args.get(idx + 1).cloned();
        }
        let prefix = format!("{name}=");
        if let Some(val) = arg.strip_prefix(&prefix) {
            return Some(val.to_string());
        }
    }
    None
}

fn cmd_scope_hash(args: &[String]) -> CoreResult<Value> {
    let raw_path = flag_value(args, "--path")
        .or_else(|| args.first().cloned())
        .ok_or_else(|| CoreError::Validation("scope-hash requires <path>".to_string()))?;
    let path = PathBuf::from(&raw_path);
    let canonical = canonical_scope_path(&path)?;
    let hash = scope_hash(&path)?;
    let names = InstanceNames::from_scope_hash(hash);
    Ok(json!({
        "canonical_path": canonical,
        "scope_hash": names.scope_hash,
        "mutex_name": names.mutex_name,
        "raise_event_name": names.raise_event_name,
    }))
}

fn cmd_decimal(args: &[String]) -> CoreResult<Value> {
    let raw = flag_value(args, "--value")
        .or_else(|| args.first().cloned())
        .ok_or_else(|| CoreError::Validation("decimal requires --value <v>".to_string()))?;
    let mode = flag_value(args, "--mode").unwrap_or_else(|| "parse".to_string());
    let parsed = parse_decimal_str(&raw, "value")?;
    let result = match mode.as_str() {
        "parse" => parsed,
        "cost6" => quantize_cost_6dp(parsed),
        "fx2" => quantize_fx_2dp(parsed),
        other => {
            return Err(CoreError::Validation(format!(
                "unknown decimal mode: {other}"
            )))
        }
    };
    Ok(json!({
        "raw": raw,
        "mode": mode,
        "canonical": decimal_to_str(result),
    }))
}

fn cmd_schema_roundtrip(args: &[String]) -> CoreResult<Value> {
    let kind = flag_value(args, "--kind").ok_or_else(|| {
        CoreError::Validation("schema-roundtrip requires --kind <kind>".to_string())
    })?;
    let input_text = match flag_value(args, "--file") {
        Some(path) => fs::read_to_string(path)?,
        None => {
            let mut buf = String::new();
            io::stdin().read_to_string(&mut buf)?;
            buf
        }
    };
    let val: Value = serde_json::from_str(&input_text)?;
    let normalized = match kind.as_str() {
        "config" => serde_json::to_value(ConfigFile::from_json_tolerant(&val))?,
        "agents" => {
            let (doc, migrated) = AgentsFile::from_json_with_migration(&val);
            json!({ "migrated": migrated, "document": doc })
        }
        "appearance" => serde_json::to_value(AppearancePreferences::from_json_tolerant(&val))?,
        "widget" => serde_json::to_value(WidgetFile::from_json_tolerant(&val))?,
        "window-geometry" => serde_json::to_value(parse_window_geometry(&val))?,
        "metered" => serde_json::to_value(MeteredPreferences::from_json_tolerant(&val))?,
        "metered-pricing" => {
            let doc: MeteredPricingFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "log-cursors" => {
            let doc: LogCursorsFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "event" => {
            let doc: MeteredLedgerEvent = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "bills" => {
            let doc: OfficialBillsFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "snapshot" => {
            let doc: SnapshotFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "history-row" => {
            let doc: HistoryRow = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "claude" => {
            let doc: ClaudePrefsFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "codex" => {
            let doc: CodexPrefsFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "hookup-prefs" => {
            let doc: HookupPrefsFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        "models" => {
            let doc: ModelsCacheFile = serde_json::from_value(val)?;
            serde_json::to_value(doc)?
        }
        other => {
            return Err(CoreError::Validation(format!(
                "unsupported schema kind: {other}"
            )))
        }
    };
    Ok(normalized)
}

fn cmd_ledger_migrate(args: &[String]) -> CoreResult<Value> {
    let events_dir = flag_value(args, "--events-dir").ok_or_else(|| {
        CoreError::Validation("ledger-migrate requires --events-dir <dir>".to_string())
    })?;
    let db_path = flag_value(args, "--db")
        .ok_or_else(|| CoreError::Validation("ledger-migrate requires --db <path>".to_string()))?;
    let mut ledger = MeteredLedger::open(&PathBuf::from(db_path))?;
    let report = ledger.migrate_jsonl_dir(&PathBuf::from(events_dir))?;
    Ok(serde_json::to_value(report)?)
}

const ALLOWED_ORACLE_WINCRED_PREFIXES: &[&str] = &[
    "TokenPlanMonitor.M0Interop.",
    "TokenPlanMonitor.M0Audit.",
    "TokenPlanMonitor.Test.",
    "TokenPlanMonitor.Oracle.",
];

/// Enforce strict whitelist isolation for `wincred-roundtrip` so real production
/// credentials (including compound `<slot>@TokenPlanMonitor` targets) can never be touched.
fn validate_isolated_oracle_service(raw: &str) -> CoreResult<&str> {
    let service = raw.trim();
    if service.is_empty() {
        return Err(CoreError::Validation(
            "wincred-roundtrip --service cannot be empty".to_string(),
        ));
    }
    if service.contains('@') {
        return Err(CoreError::Validation(
            "refusing wincred-roundtrip service containing '@' (compound target bypass blocked)"
                .to_string(),
        ));
    }
    if service
        .to_ascii_lowercase()
        .ends_with(&KEYRING_SERVICE.to_ascii_lowercase())
    {
        return Err(CoreError::Validation(
            "refusing wincred-roundtrip service ending with TokenPlanMonitor".to_string(),
        ));
    }
    let matched_prefix = ALLOWED_ORACLE_WINCRED_PREFIXES
        .iter()
        .find(|&&prefix| service.starts_with(prefix) && service.len() > prefix.len());
    if matched_prefix.is_none() {
        return Err(CoreError::Validation(format!(
            "wincred-roundtrip --service must start with an allowed isolated prefix ({})",
            ALLOWED_ORACLE_WINCRED_PREFIXES.join(", ")
        )));
    }
    Ok(service)
}

fn cmd_wincred_roundtrip(args: &[String]) -> CoreResult<Value> {
    let raw_service = flag_value(args, "--service").ok_or_else(|| {
        CoreError::Validation("wincred-roundtrip requires --service <isolated-service>".to_string())
    })?;
    let service = validate_isolated_oracle_service(&raw_service)?.to_string();

    #[cfg(not(windows))]
    {
        let _ = (args, &service);
        Err(CoreError::Vault(
            "wincred-roundtrip is Windows-only".to_string(),
        ))
    }

    #[cfg(windows)]
    {
        let ring = tpm_core::vault::WinVaultKeyring::windows(service.trim());
        let action = flag_value(args, "--action").unwrap_or_else(|| "probe".to_string());
        let username = flag_value(args, "--username").unwrap_or_else(|| "probe".to_string());

        match action.as_str() {
            "set" => {
                let secret = flag_value(args, "--secret").ok_or_else(|| {
                    CoreError::Validation(
                        "wincred-roundtrip --action set requires --secret".to_string(),
                    )
                })?;
                ring.set_password(&username, &secret)?;
                Ok(json!({ "ok": true, "service": service, "action": "set", "username": username }))
            }
            "get" => {
                let value = ring.get_password(&username)?;
                Ok(
                    json!({ "ok": true, "service": service, "action": "get", "username": username, "value": value }),
                )
            }
            "delete" => {
                let deleted = ring.delete_password(&username)?;
                Ok(
                    json!({ "ok": true, "service": service, "action": "delete", "username": username, "deleted": deleted }),
                )
            }
            "probe" => {
                let secret = flag_value(args, "--secret")
                    .unwrap_or_else(|| "oracle-probe-你好🚀".to_string());
                ring.set_password(&username, &secret)?;
                let got = ring.get_password(&username)?;
                let deleted = ring.delete_password(&username)?;
                let after = ring.get_password(&username)?;
                Ok(json!({
                    "ok": got.as_deref() == Some(secret.as_str()) && deleted && after.is_none(),
                    "service": service,
                    "matched": got.as_deref() == Some(secret.as_str()),
                    "deleted": deleted,
                    "after_delete_is_none": after.is_none(),
                }))
            }
            other => Err(CoreError::Validation(format!(
                "unknown wincred action: {other}"
            ))),
        }
    }
}

fn cmd_instance_interop(args: &[String]) -> CoreResult<Value> {
    let data_dir = flag_value(args, "--data-dir").ok_or_else(|| {
        CoreError::Validation("instance-interop requires --data-dir <dir>".to_string())
    })?;
    let action = flag_value(args, "--action").unwrap_or_else(|| "signal".to_string());
    let timeout_ms: u32 = flag_value(args, "--timeout-ms")
        .and_then(|s| s.parse().ok())
        .unwrap_or(5000);

    let mut inst = SingleInstance::for_data_dir(&PathBuf::from(&data_dir))?;
    let names = inst.names().clone();
    match action.as_str() {
        "hold" => {
            let acquired = inst.acquire()?;
            if !acquired {
                return Ok(json!({
                    "acquired": false,
                    "raised": false,
                    "scope_hash": names.scope_hash,
                    "mutex_name": names.mutex_name,
                    "raise_event_name": names.raise_event_name,
                }));
            }
            // Emit READY marker on stderr so parent test knows Mutex & Event are active.
            let mut err = io::stderr();
            let _ = writeln!(err, "READY");
            let _ = err.flush();
            let raised = inst.wait_raise_signal(timeout_ms)?;
            inst.release();
            Ok(json!({
                "acquired": true,
                "raised": raised,
                "scope_hash": names.scope_hash,
                "mutex_name": names.mutex_name,
                "raise_event_name": names.raise_event_name,
            }))
        }
        "signal" => {
            let acquired = inst.acquire()?;
            let signaled = if acquired {
                inst.release();
                false
            } else {
                inst.signal_existing()?
            };
            Ok(json!({
                "acquired": acquired,
                "signaled": signaled,
                "scope_hash": names.scope_hash,
                "mutex_name": names.mutex_name,
                "raise_event_name": names.raise_event_name,
            }))
        }
        other => Err(CoreError::Validation(format!(
            "unknown instance-interop action: {other}"
        ))),
    }
}

fn read_fixture_json(args: &[String]) -> CoreResult<Value> {
    let text = match flag_value(args, "--file")
        .or_else(|| args.first().filter(|a| !a.starts_with('-')).cloned())
    {
        Some(path) => fs::read_to_string(path)?,
        None => {
            let mut buf = String::new();
            io::stdin().read_to_string(&mut buf)?;
            buf
        }
    };
    Ok(serde_json::from_str(&text)?)
}

fn cmd_suite1_provider(args: &[String]) -> CoreResult<Value> {
    let fixture = read_fixture_json(args)?;
    suite1::run_suite1_fixture(&fixture)
}

fn cmd_suite2_metered_readers(args: &[String]) -> CoreResult<Value> {
    let fixture = read_fixture_json(args)?;
    suite2::run_suite2_fixture(&fixture)
}

fn cmd_suite3_reconciler_stats(args: &[String]) -> CoreResult<Value> {
    let fixture = read_fixture_json(args)?;
    suite3::run_suite3_fixture(&fixture)
}

fn cmd_suite4_agents_orca(args: &[String]) -> CoreResult<Value> {
    let fixture = read_fixture_json(args)?;
    suite4::run_suite4_fixture(&fixture)
}

fn cmd_suite5_hookup(args: &[String]) -> CoreResult<Value> {
    let fixture = read_fixture_json(args)?;
    suite5::run_suite5_fixture(&fixture)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wincred_oracle_service_whitelist_blocks_production_and_compound_bypass() {
        // Allowed isolated prefixes with non-empty suffix.
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.M0Interop.abc123").is_ok());
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.M0Audit.run1").is_ok());
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.Test.case1").is_ok());
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.Oracle.probe").is_ok());

        // Production bare name & case variants blocked.
        assert!(validate_isolated_oracle_service("TokenPlanMonitor").is_err());
        assert!(validate_isolated_oracle_service("tokenplanmonitor").is_err());
        assert!(validate_isolated_oracle_service(" TokenPlanMonitor ").is_err());

        // Compound target bypasses blocked.
        assert!(
            validate_isolated_oracle_service("plan:default:credentials@TokenPlanMonitor").is_err()
        );
        assert!(
            validate_isolated_oracle_service("volcengine_access_key_id@TokenPlanMonitor").is_err()
        );
        assert!(
            validate_isolated_oracle_service("TokenPlanMonitor.Test.x@TokenPlanMonitor").is_err()
        );
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.Test.a@b").is_err());

        // Suffix ending in TokenPlanMonitor or empty suffix or arbitrary name blocked.
        assert!(
            validate_isolated_oracle_service("TokenPlanMonitor.Test.TokenPlanMonitor").is_err()
        );
        assert!(validate_isolated_oracle_service("TokenPlanMonitor.Test.").is_err());
        assert!(validate_isolated_oracle_service("ArbitraryService").is_err());
        assert!(validate_isolated_oracle_service("").is_err());
    }
}
