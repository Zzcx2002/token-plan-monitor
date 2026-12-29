#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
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
mod app_drag;
#[cfg(windows)]
mod app_events;
#[cfg(windows)]
mod app_live_resize;
#[cfg(windows)]
mod app_runtime_ops;
#[cfg(all(windows, feature = "bench-harness"))]
mod bench;
#[cfg(all(windows, feature = "bench-harness"))]
mod bench_scenes;
mod cli_ops;
#[cfg(windows)]
mod collector;
#[cfg(windows)]
mod collector_agent_signals;
#[cfg(windows)]
mod collector_agents;
#[cfg(windows)]
mod collector_cycle;
#[cfg(windows)]
mod collector_history_io;
#[cfg(windows)]
mod collector_live;
#[cfg(all(test, windows))]
mod collector_live_tests;
#[cfg(windows)]
mod collector_local_providers;
#[cfg(windows)]
mod collector_metered;
#[cfg(windows)]
mod collector_metered_agg;
#[cfg(windows)]
mod collector_metered_balance;
#[cfg(windows)]
mod collector_metered_dashboard;
#[cfg(windows)]
mod collector_orca_agents;
#[cfg(windows)]
mod collector_plan_view;
#[cfg(windows)]
mod collector_proxy;
#[cfg(windows)]
mod collector_readers;
#[cfg(windows)]
mod collector_retention;
#[cfg(all(test, windows))]
mod collector_streaming_tests;
#[cfg(all(test, windows))]
mod collector_tests;
#[cfg(all(test, windows))]
mod gate9_display_text_tests;
#[cfg(all(test, windows))]
mod gate_r10_extra_tests;
#[cfg(all(test, windows))]
mod gate_r10_tests;
#[cfg(all(test, windows))]
mod gate_r10b3_tests;
#[cfg(all(test, windows))]
mod gate_r10b_extra_tests;
#[cfg(all(test, windows))]
mod gate_r10b_tests;
#[cfg(all(test, windows))]
mod gate_r10c_tests;
#[cfg(all(test, windows))]
mod gate_r10d_tests;
#[cfg(all(test, windows))]
mod gate_r10e_2_r2_tests;
#[cfg(all(test, windows))]
mod gate_r10e_2_tests;
#[cfg(all(test, windows))]
mod gate_r10e_tests;
#[cfg(all(test, windows))]
mod gate_r6_hierarchy_tests;
#[cfg(all(test, windows))]
mod gate_r7_island_tests;
#[cfg(all(test, windows))]
mod gate_r9_sidebar_tests;
#[cfg(all(test, windows))]
mod live_hwnd_invariants_tests;
#[cfg(all(test, windows))]
mod live_hwnd_tray_tests;
#[cfg(windows)]
mod logging;
#[cfg(windows)]
mod main_window;
#[cfg(windows)]
mod render;
#[cfg(all(test, windows))]
mod review_r1_gate1_tests;
#[cfg(all(test, windows))]
mod review_r1_gates_tests;
#[cfg(windows)]
mod state;
#[cfg(windows)]
mod state_dashboard;
#[cfg(all(windows, any(test, feature = "bench-harness")))]
mod state_fixtures;
#[cfg(windows)]
mod state_load;
#[cfg(windows)]
mod state_m3;
#[cfg(all(windows, any(test, feature = "bench-harness", feature = "ui-snapshot")))]
mod state_m3_fixture;
#[cfg(all(test, windows))]
mod static_hygiene_tests;
#[cfg(windows)]
mod surfaces;
#[cfg(all(windows, feature = "bench-harness"))]
mod telemetry;
#[cfg(all(windows, any(test, feature = "bench-harness")))]
mod telemetry_m3;
#[cfg(windows)]
mod tray_ctrl;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_extra;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r10;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r10b;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r10d;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r10e;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r11;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r11_hresize;
#[cfg(all(windows, feature = "ui-snapshot"))]
mod ui_snapshot_scenes_r8_2;
#[cfg(all(test, windows))]
mod wave_r3b_tests;
#[cfg(windows)]
mod win32_sys;

use std::env;
use std::path::PathBuf;
use std::process::ExitCode;

use tpm_core::hook::run_hook_cli;
#[cfg(windows)]
use tpm_core::paths::data_directory;

const SELF_CHECK_REPORT: &str = "self-check-result.txt";

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();
    if args.get(1).map(String::as_str) == Some("agent-hook") {
        let code = run_hook_cli(&args[2..], None);
        return ExitCode::from((code & 0xFF) as u8);
    }
    if args.iter().skip(1).any(|a| a == "--self-check") {
        let skip_vault = args.iter().skip(1).any(|a| a == "--skip-vault");
        let report_path = env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(|d| d.join(SELF_CHECK_REPORT)))
            .unwrap_or_else(|| PathBuf::from(SELF_CHECK_REPORT));
        return match cli_ops::run_self_check_to(&report_path, skip_vault) {
            Ok(summary) => {
                println!("{summary}");
                ExitCode::SUCCESS
            }
            Err(err) => {
                eprintln!("self-check failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    if args.iter().skip(1).any(|a| a == "--migrate-only") {
        return match cli_ops::run_migrate_only() {
            Ok(summary) => {
                println!("{summary}");
                ExitCode::SUCCESS
            }
            Err(err) => {
                eprintln!("migrate-only failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(windows)]
    if args.iter().skip(1).any(|a| a == "--quit-running") {
        let data_dir = data_directory();
        return match tpm_core::instance::SingleInstance::for_data_dir(&data_dir)
            .and_then(|inst| inst.signal_quit())
        {
            Ok(_) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("quit-running failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(all(windows, feature = "bench-harness"))]
    if args.iter().skip(1).any(|a| a == "--render-bench") {
        return match bench::run_render_bench() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("render-bench failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(all(windows, feature = "bench-harness"))]
    if args.iter().skip(1).any(|a| a == "--scroll-bench") {
        return match bench::run_scroll_bench() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("scroll-bench failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(all(windows, feature = "bench-harness"))]
    if args.iter().skip(1).any(|a| a == "--m2-telemetry") {
        return match telemetry::run_m2_telemetry() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("m2-telemetry failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(all(windows, feature = "bench-harness"))]
    if args.iter().skip(1).any(|a| a == "--m3-telemetry") {
        return match telemetry_m3::run_m3_telemetry() {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("m3-telemetry failed: {err}");
                ExitCode::FAILURE
            }
        };
    }
    #[cfg(all(windows, feature = "ui-snapshot"))]
    if let Some(pos) = args.iter().position(|a| a == "--export-ui-snapshots") {
        let out_arg = args
            .get(pos + 1)
            .filter(|a| !a.starts_with('-'))
            .map(PathBuf::from);
        return match ui_snapshot::run_export_ui_snapshots(out_arg) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                eprintln!("export-ui-snapshots failed: {err}");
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
        let no_tray = args.iter().skip(1).any(|a| a == "--no-tray");
        logging::install_panic_hook(&data_dir);
        match app::run_resident_app(&data_dir, no_tray) {
            Ok(()) => ExitCode::SUCCESS,
            Err(err) => {
                logging::log_error("main", &format!("tpm-win failed: {err}"));
                eprintln!("tpm-win failed: {err}");
                ExitCode::FAILURE
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use tpm_core::error::CoreResult;

    #[test]
    fn self_check_propagates_report_write_failure() -> CoreResult<()> {
        // Point report path at an existing directory so `fs::write` must fail and propagate.
        let dir = env::temp_dir().join(format!(
            "tpm-self-check-dir-{}",
            uuid::Uuid::new_v4().simple()
        ));
        fs::create_dir_all(&dir)?;
        let res = cli_ops::write_self_check_report(&dir, &["SELF-CHECK OK".to_string()]);
        let _ = fs::remove_dir_all(&dir);
        assert!(res.is_err());
        Ok(())
    }
}
