#![forbid(unsafe_code)]

//! Line-1 zero-GUI CLI fast paths (`--self-check`, `--migrate-only`).
//! Emits structured JSON to stdout with zero DirectWrite / GDI / icon initialization.

use std::env;
use std::fs;
use std::path::Path;

use serde_json::json;
use tpm_core::error::{CoreError, CoreResult};
use tpm_core::ledger::dual_write::migrate_with_integrity_check;
use tpm_core::ledger::MeteredLedger;
use tpm_core::paths::{data_directory, dir_is_writable, log_directory};
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::{read_json_value, write_schema_json};

pub const TPM_ABI_VERSION: u32 = tpm_core::runtime::TPM_CONTRACT_ABI_VERSION;

pub(crate) fn write_self_check_report(report_path: &Path, lines: &[String]) -> CoreResult<()> {
    let payload = lines.join("\n") + "\n";
    fs::write(report_path, payload)?;
    Ok(())
}

/// Run `--self-check` with optional `--skip-vault` and emit structured JSON to stdout.
pub fn run_self_check_to(report_path: &Path, skip_vault: bool) -> CoreResult<serde_json::Value> {
    let data_dir = data_directory();
    let log_dir = log_directory();
    run_self_check_with_dirs(&data_dir, &log_dir, report_path, skip_vault)
}

fn run_self_check_with_dirs(
    data_dir: &Path,
    log_dir: &Path,
    report_path: &Path,
    skip_vault: bool,
) -> CoreResult<serde_json::Value> {
    let mut lines: Vec<String> = Vec::new();
    let mut resolved_data_dir = String::new();
    let mut vault_ok = false;
    let mut dual_write_compat = true;

    let outcome = (|| -> CoreResult<()> {
        resolved_data_dir = data_dir.display().to_string();
        if !dir_is_writable(data_dir) {
            return Err(CoreError::Validation(format!(
                "data_dir is not writable: {}",
                data_dir.display()
            )));
        }
        lines.push(format!(
            "ok: paths resolved and writable (data={}, logs={})",
            data_dir.display(),
            log_dir.display()
        ));

        let conn = rusqlite::Connection::open_in_memory()?;
        let probe: i64 = conn.query_row("SELECT 1", [], |r| r.get(0))?;
        if probe != 1 {
            return Err(CoreError::Validation(
                "sqlite3 in-memory probe failed".to_string(),
            ));
        }
        lines.push("ok: rusqlite bundled in-memory probe".to_string());

        let ledger_path = data_dir.join("metered").join("ledger.sqlite3");
        if ledger_path.is_file() {
            if let Ok(lconn) = rusqlite::Connection::open_with_flags(
                &ledger_path,
                rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY
                    | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX,
            ) {
                if let Ok(val) = lconn.query_row(
                    "SELECT value FROM schema_meta WHERE key = 'jsonl_dual_write_compat'",
                    [],
                    |r| r.get::<_, String>(0),
                ) {
                    dual_write_compat = val != "0";
                }
            }
        }

        let tmp = env::temp_dir().join(format!("tpm-self-check-{}", uuid::Uuid::new_v4().simple()));
        fs::create_dir_all(&tmp)?;
        let cfg_path = tmp.join("config.json");
        let cfg = ConfigFile::default();
        write_schema_json(&cfg_path, &cfg, true)?;
        let loaded = read_json_value(&cfg_path)?
            .map(|v| ConfigFile::from_json_tolerant(&v))
            .unwrap_or_default();
        let _ = fs::remove_dir_all(&tmp);
        if loaded != cfg {
            return Err(CoreError::Validation(
                "config JSON roundtrip mismatch".to_string(),
            ));
        }
        lines.push("ok: config.json roundtrip in temporary directory".to_string());

        #[cfg(windows)]
        if !skip_vault {
            tpm_core::vault::run_self_check_probe()?;
            vault_ok = true;
            lines.push(
                "ok: Windows Credential Manager TokenPlanMonitor.SelfCheck/probe roundtrip"
                    .to_string(),
            );
        } else {
            lines.push("ok: vault probe skipped (--skip-vault)".to_string());
        }

        #[cfg(not(windows))]
        {
            let _ = skip_vault;
        }

        Ok(())
    })();

    match outcome {
        Ok(()) => {
            lines.push("SELF-CHECK OK".to_string());
            write_self_check_report(report_path, &lines)?;
            Ok(json!({
                "ok": true,
                "version": env!("CARGO_PKG_VERSION"),
                "abi_version": TPM_ABI_VERSION,
                "data_dir": resolved_data_dir,
                "vault_ok": vault_ok,
                "vault_skipped": skip_vault,
                "dual_write_compat": dual_write_compat,
            }))
        }
        Err(err) => {
            lines.push("SELF-CHECK FAILED".to_string());
            lines.push(err.to_string());
            if let Err(write_err) = write_self_check_report(report_path, &lines) {
                eprintln!(
                    "failed to write self-check report to {}: {write_err}",
                    report_path.display()
                );
            }
            Err(err)
        }
    }
}

/// Run idempotent non-destructive `--migrate-only` against `data_directory()` and emit JSON.
pub fn run_migrate_only() -> CoreResult<serde_json::Value> {
    let data_dir = data_directory();
    let events_dir = data_dir.join("metered").join("events");
    let mut ledger = MeteredLedger::open_in_data_dir(&data_dir)?;
    let summary = migrate_with_integrity_check(&mut ledger, &events_dir)?;
    Ok(json!({
        "ok": summary.verified && summary.jsonl_intact,
        "data_dir": data_dir.display().to_string(),
        "migrated_events": summary.totals.distinct_count,
        "dual_write_compat": if summary.jsonl_dual_write_compat { 1 } else { 0 },
        "jsonl_intact": summary.jsonl_intact,
        "files_scanned": summary.files_scanned,
        "lines_read": summary.lines_read,
        "lines_skipped": summary.lines_skipped,
        "elapsed_ms": summary.elapsed_ms,
        "totals": summary.totals,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn self_check_emits_aligned_contract_abi_version_2() -> CoreResult<()> {
        assert_eq!(TPM_ABI_VERSION, 2);
        assert_eq!(TPM_ABI_VERSION, tpm_core::runtime::TPM_CONTRACT_ABI_VERSION);

        let root = env::temp_dir().join(format!(
            "tpm-cli-self-check-{}",
            uuid::Uuid::new_v4().simple()
        ));
        let data_dir = root.join("data");
        let log_dir = root.join("logs");
        let report_path = root.join("self-check-result.txt");
        fs::create_dir_all(&data_dir)?;
        fs::create_dir_all(&log_dir)?;

        let outcome = run_self_check_with_dirs(&data_dir, &log_dir, &report_path, true);
        let _ = fs::remove_dir_all(&root);
        let res = outcome?;
        assert_eq!(res["ok"], json!(true));
        assert_eq!(res["abi_version"], json!(2));
        Ok(())
    }
}
