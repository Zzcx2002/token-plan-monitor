#![deny(unsafe_op_in_unsafe_fn)]

//! Zero-GUI fast-dispatch entrypoint for `tpm-win`.
//! Line 1 of `main()` intercepts `agent-hook` and `--self-check` with zero
//! DirectWrite / GDI / icon initialization.

#[cfg(windows)]
mod alerts;
#[cfg(windows)]
mod app;
#[cfg(windows)]
mod app_dispatch;
#[cfg(windows)]
mod bench;
#[cfg(windows)]
mod bench_scenes;
#[cfg(windows)]
mod collector;
#[cfg(windows)]
mod collector_agents;
#[cfg(windows)]
mod collector_live;
#[cfg(all(test, windows))]
mod collector_live_tests;
#[cfg(windows)]
mod collector_metered;
#[cfg(windows)]
mod main_window;
#[cfg(windows)]
mod render;
#[cfg(windows)]
mod state;
#[cfg(windows)]
mod state_load;
#[cfg(windows)]
mod state_m3;
#[cfg(windows)]
mod state_m3_fixture;
#[cfg(windows)]
mod surfaces;
#[cfg(windows)]
mod telemetry;
#[cfg(windows)]
mod telemetry_m3;
#[cfg(windows)]
mod win32_sys;

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use tpm_core::error::CoreResult;
use tpm_core::hook::run_hook_cli;
use tpm_core::paths::{data_directory, log_directory};
use tpm_core::schema::config::ConfigFile;
use tpm_core::schema::{read_json_value, write_schema_json};

const SELF_CHECK_REPORT: &str = "self-check-result.txt";

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    if args.get(1).map(String::as_str) == Some("agent-hook") {
        let code = run_hook_cli(&args[2..], None);
        return ExitCode::from((code & 0xFF) as u8);
    }
    if args.iter().skip(1).any(|a| a == "--self-check") {
        let report_path = env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.join(SELF_CHECK_REPORT)))
            .unwrap_or_else(|| PathBuf::from(SELF_CHECK_REPORT));
        return match run_self_check_to(&report_path) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("self-check failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(windows)]
    if args.iter().skip(1).any(|a| a == "--render-bench") {
        return match bench::run_render_bench() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("render-bench failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(windows)]
    if args.iter().skip(1).any(|a| a == "--m2-telemetry") {
        return match telemetry::run_m2_telemetry() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("m2-telemetry failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(windows)]
    if args.iter().skip(1).any(|a| a == "--m3-telemetry") {
        return match telemetry_m3::run_m3_telemetry() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("m3-telemetry failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(not(windows))]
    {
        ExitCode::SUCCESS
    }
    #[cfg(windows)]
    {
        let data_dir = data_directory();
        match app::run_resident_app(&data_dir) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("tpm-win failed: {err}");
                ExitCode::FAILURE
            }
        }
    }
}

fn write_self_check_report(report_path: &Path, lines: &[String]) -> CoreResult<()> {
    let payload = lines.join("\n") + "\n";
    fs::write(report_path, payload)?;
    Ok(())
}

fn run_self_check_to(report_path: &Path) -> CoreResult<()> {
    let mut lines: Vec<String> = Vec::new();

    let outcome = (|| -> CoreResult<()> {
        let data_dir = data_directory();
        let log_dir = log_directory();
        lines.push(format!(
            "ok: paths resolved (data={}, logs={})",
            data_dir.display(),
            log_dir.display()
        ));

        let conn = rusqlite::Connection::open_in_memory()?;
        let probe: i64 = conn.query_row("SELECT 1", [], |r| r.get(0))?;
        if probe != 1 {
            return Err(tpm_core::error::CoreError::Validation(
                "sqlite3 in-memory probe failed".to_string(),
            ));
        }
        lines.push("ok: rusqlite bundled in-memory probe".to_string());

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
            return Err(tpm_core::error::CoreError::Validation(
                "config JSON roundtrip mismatch".to_string(),
            ));
        }
        lines.push("ok: config.json roundtrip in temporary directory".to_string());

        #[cfg(windows)]
        {
            tpm_core::vault::run_self_check_probe()?;
            lines.push(
                "ok: Windows Credential Manager TokenPlanMonitor.SelfCheck/probe roundtrip"
                    .to_string(),
            );
        }

        Ok(())
    })();

    match outcome {
        Ok(()) => {
            lines.push("SELF-CHECK OK".to_string());
            write_self_check_report(report_path, &lines)?;
            Ok(())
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn self_check_propagates_report_write_failure() -> CoreResult<()> {
        // Point report path at an existing directory so `fs::write` must fail and propagate.
        let dir = env::temp_dir().join(format!(
            "tpm-self-check-dir-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        let res = write_self_check_report(&dir, &["SELF-CHECK OK".to_string()]);
        let _ = fs::remove_dir_all(&dir);
        assert!(res.is_err());
        Ok(())
    }
}
