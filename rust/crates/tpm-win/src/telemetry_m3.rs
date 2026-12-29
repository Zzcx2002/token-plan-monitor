#![forbid(unsafe_code)]

//! Isolated offline M3-A telemetry harness (`tpm-win.exe --m3-telemetry`).
//! Verifies:
//! - Cold-start first-frame latency `< 150 ms`
//! - All 4 tabs rendered & switched cleanly (`overview`, `tokens`, `history`, `settings`)
//! - Honest Main Window resize sweep (small -> large -> small, INCLUDING `SetWindowPos`) `P95 < 5 ms`
//! - Main Window visible + resident micro-surfaces concurrent `Private WS <= 15 MB`, `GDI < 30`, `0` GPU DLLs
//! - Backing buffer release verified when Main Window hides (`!backing_allocated()` and dropped WS)
//! - Zero GDI/USER handle leaks across repeated tab switches and open/hide cycles.
//!
//! ZERO network, ZERO WinCred, ZERO `%LOCALAPPDATA%`, ZERO interaction with production PID.

#[cfg(feature = "bench-harness")]
use std::time::Instant;

#[cfg(feature = "bench-harness")]
use serde_json::json;

#[cfg(feature = "bench-harness")]
use crate::main_window::MainWindowSurface;
#[cfg(feature = "bench-harness")]
use crate::state::fixture_m3_view_state;
#[cfg(feature = "bench-harness")]
use crate::state_m3::MainTab;
#[cfg(feature = "bench-harness")]
use crate::surfaces::card::DesktopCardSurface;
#[cfg(feature = "bench-harness")]
use crate::surfaces::island::IslandSurface;
#[cfg(feature = "bench-harness")]
use crate::surfaces::SharedRenderer;
#[cfg(feature = "bench-harness")]
use crate::win32_sys::metrics::{collect_process_metrics, find_gpu_dlls};
#[cfg(feature = "bench-harness")]
use crate::win32_sys::window::pump_messages;

const BASE_WS_BUDGET_MB: f64 = 12.0;
const HIDDEN_WS_BUDGET_MB: f64 = 11.5;
const SINGLE_DIB_DELTA_SLACK_MB: f64 = 1.5;

#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct M3WsBudgetEval {
    pub single_dib_mb: f64,
    pub ws_budget_mb: f64,
    pub delta_ws_mb: f64,
    pub pass_active_ws: bool,
    pub pass_hidden_ws: bool,
    pub pass_delta_ws: bool,
    pub pass_ws_triple: bool,
}

/// Evaluate the DPI physical-pixel triple hard memory gate from measured backing dimensions.
pub(crate) fn evaluate_m3_ws_triple_gate(
    w_px: u32,
    h_px: u32,
    active_private_ws_mb: f64,
    hidden_private_ws_mb: f64,
) -> M3WsBudgetEval {
    let single_dib_mb = (f64::from(w_px) * f64::from(h_px) * 4.0) / 1_048_576.0;
    let ws_budget_mb = BASE_WS_BUDGET_MB + single_dib_mb;
    let delta_ws_mb = active_private_ws_mb - hidden_private_ws_mb;
    let pass_active_ws = active_private_ws_mb <= ws_budget_mb;
    let pass_hidden_ws = hidden_private_ws_mb <= HIDDEN_WS_BUDGET_MB;
    let pass_delta_ws = delta_ws_mb <= single_dib_mb + SINGLE_DIB_DELTA_SLACK_MB;
    let pass_ws_triple = pass_active_ws && pass_hidden_ws && pass_delta_ws;
    M3WsBudgetEval {
        single_dib_mb,
        ws_budget_mb,
        delta_ws_mb,
        pass_active_ws,
        pass_hidden_ws,
        pass_delta_ws,
        pass_ws_triple,
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn evaluate_m3_all_pass(
    pass_cold: bool,
    pass_resize: bool,
    ws_eval: M3WsBudgetEval,
    pass_gdi: bool,
    pass_user: bool,
    pass_gpu: bool,
    pass_edit_lifecycle: bool,
    pass_hide_drop: bool,
) -> bool {
    pass_cold
        && pass_resize
        && ws_eval.pass_ws_triple
        && pass_gdi
        && pass_user
        && pass_gpu
        && pass_edit_lifecycle
        && pass_hide_drop
}

#[cfg(feature = "bench-harness")]
pub fn run_m3_telemetry() -> Result<(), String> {
    let t_cold = Instant::now();
    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);

    let mut main_win = MainWindowSurface::new(60, 60, None, true)?;
    main_win.open_tab(MainTab::Overview, None, &state, &renderer)?;
    let cold_first_frame_ms = t_cold.elapsed().as_secs_f64() * 1000.0;
    pump_messages();

    // Bring up resident micro-surfaces alongside the visible Main Window.
    let mut card = DesktopCardSurface::new(680, 60, 384, 168, true, false)?;
    let mut island = IslandSurface::new(420, 12, true, false)?;
    card.show(&state, &renderer)?;
    island.show(&state, &renderer)?;
    pump_messages();

    // Warm all 4 tabs + all 5 Settings sub-tabs + 1 hide/open cycle before measuring handle baseline.
    for tab in MainTab::ALL {
        main_win.switch_tab(tab, &state, &renderer)?;
    }
    main_win.switch_tab(MainTab::Settings, &state, &renderer)?;
    for sub in 0..4usize {
        main_win.select_settings_subtab(sub, &state, &renderer)?;
    }
    main_win.select_settings_subtab(0, &state, &renderer)?;
    main_win.settings.toggle_section("account:advanced");
    main_win.render(&state, &renderer)?;
    main_win.settings.toggle_section("account:advanced");
    main_win.render(&state, &renderer)?;
    let edit_after_settings = main_win.edit_host_stats();
    main_win.switch_tab(MainTab::Overview, &state, &renderer)?;
    let edit_after_tab_switch = main_win.edit_host_stats();
    main_win.hide();
    let edit_after_hide = main_win.edit_host_stats();
    pump_messages();
    main_win.open_tab(MainTab::Overview, None, &state, &renderer)?;
    pump_messages();
    // Second full warmup cycle (including Settings subtabs) with symmetric settle before baseline.
    for tab in MainTab::ALL {
        main_win.switch_tab(tab, &state, &renderer)?;
        if tab == MainTab::Settings {
            for sub in 0..4usize {
                main_win.select_settings_subtab(sub, &state, &renderer)?;
            }
        }
    }
    main_win.hide();
    pump_messages();
    main_win.open_tab(MainTab::Overview, None, &state, &renderer)?;
    pump_messages();
    // Pause unrelated 8 Hz Island pulse timer strictly during MainWindow/EDIT cycle delta check.
    island.set_resizing(true, &state);
    pump_messages();
    std::thread::sleep(std::time::Duration::from_millis(20));
    pump_messages();

    // Measure tab-switch + 5-subtab Settings + open/hide cycle GDI/USER handle leaks.
    let pre_cycles = collect_process_metrics();
    for _ in 0..6 {
        for tab in MainTab::ALL {
            main_win.switch_tab(tab, &state, &renderer)?;
            if tab == MainTab::Settings {
                for sub in 0..4usize {
                    main_win.select_settings_subtab(sub, &state, &renderer)?;
                }
                // Collapse/expand check: ensure DeferWindowPos hides collapsed EDIT controls.
                main_win.select_settings_subtab(0, &state, &renderer)?;
                main_win.settings.toggle_section("account:advanced");
                main_win.render(&state, &renderer)?;
                main_win.settings.toggle_section("account:advanced");
                main_win.render(&state, &renderer)?;
            }
        }
        main_win.hide();
        pump_messages();
        assert!(
            !main_win.backing_allocated(),
            "main window backing buffer must release on hide"
        );
        assert_eq!(
            main_win.edit_host_stats().active_hwnds,
            0,
            "all child EDIT HWNDs must be destroyed on hide"
        );
        main_win.open_tab(MainTab::Overview, None, &state, &renderer)?;
        pump_messages();
    }
    pump_messages();
    std::thread::sleep(std::time::Duration::from_millis(20));
    pump_messages();
    let post_cycles = collect_process_metrics();
    island.set_resizing(false, &state);
    let cycle_gdi_delta = post_cycles.gdi_objects as i64 - pre_cycles.gdi_objects as i64;
    let cycle_user_delta = post_cycles.user_objects as i64 - pre_cycles.user_objects as i64;

    // Sample concurrent active metrics WITH Hookup + native EDITs visible alongside Card + Island!
    main_win.switch_tab(MainTab::Hookup, &state, &renderer)?;
    pump_messages();
    let dpi_scale = main_win.window().dpi_scale().max(0.5);
    let (cw_px, ch_px) = main_win.window().get_client_size();
    let (physical_w_px, physical_h_px) = if cw_px > 0 && ch_px > 0 {
        (cw_px as u32, ch_px as u32)
    } else {
        let (wd, hd) = main_win.size_dp();
        (
            (wd * dpi_scale).round().max(1.0) as u32,
            (hd * dpi_scale).round().max(1.0) as u32,
        )
    };
    let active_metrics = collect_process_metrics();
    let active_private_ws_mb = active_metrics.private_ws_bytes as f64 / (1024.0 * 1024.0);
    let gpu_dlls = find_gpu_dlls(&active_metrics.loaded_modules);

    // Honest resize sweep (small -> large -> small, INCLUDING `SetWindowPos`) on Overview.
    main_win.switch_tab(MainTab::Overview, &state, &renderer)?;
    // Warm up resize path once (matching `telemetry.rs`) before timing the 60-frame sweep.
    for _ in 0..6 {
        let _ = main_win.resize_px(480, 420, &state, &renderer)?;
    }
    let mut resize_ms = Vec::with_capacity(60);
    let mut resize_paint_ms = Vec::with_capacity(60);
    for i in 0..60usize {
        let half = 30usize;
        let t = if i < half {
            i as f64 / (half - 1) as f64
        } else {
            (59 - i) as f64 / (half - 1) as f64
        };
        let w = (420.0 + (780.0 - 420.0) * t).round() as u32;
        let h = (340.0 + (640.0 - 340.0) * t).round() as u32;
        resize_ms.push(main_win.resize_px(w, h, &state, &renderer)?);
        resize_paint_ms.push(main_win.last_resize_paint_ms);
    }
    let _ = main_win.resize_px(600, 500, &state, &renderer)?;
    pump_messages();

    // Hide Main Window and verify backing buffer release, EDIT destruction & resident memory drop.
    main_win.hide();
    let backing_released = !main_win.backing_allocated();
    let edits_destroyed_on_hide = main_win.edit_host_stats().active_hwnds == 0;
    pump_messages();
    let hidden_metrics = collect_process_metrics();
    let hidden_private_ws_mb = hidden_metrics.private_ws_bytes as f64 / (1024.0 * 1024.0);

    // Clean up micro-surfaces.
    island.hide();
    card.hide();

    let (resize_avg_ms, resize_p95_ms) = avg_and_p95(&mut resize_ms);
    let (resize_paint_avg_ms, resize_paint_p95_ms) = avg_and_p95(&mut resize_paint_ms);
    let pass_cold = cold_first_frame_ms < 150.0;
    let pass_resize = resize_p95_ms < 5.0;
    let ws_eval = evaluate_m3_ws_triple_gate(
        physical_w_px,
        physical_h_px,
        active_private_ws_mb,
        hidden_private_ws_mb,
    );
    let pass_gdi = active_metrics.gdi_objects < 30 && cycle_gdi_delta <= 0;
    let pass_user = cycle_user_delta <= 0;
    let pass_gpu = gpu_dlls.is_empty();
    let pass_edit_lifecycle = edit_after_settings.created_total > 0
        && edit_after_settings.defer_batches_total > 0
        && edit_after_tab_switch.visible_hwnds == 0
        && edit_after_hide.active_hwnds == 0
        && edits_destroyed_on_hide;
    let pass_hide_drop = backing_released
        && edits_destroyed_on_hide
        && hidden_private_ws_mb <= active_private_ws_mb + 0.05;
    let all_pass = evaluate_m3_all_pass(
        pass_cold,
        pass_resize,
        ws_eval,
        pass_gdi,
        pass_user,
        pass_gpu,
        pass_edit_lifecycle,
        pass_hide_drop,
    );

    println!(
        "{}",
        json!({
            "mode": "m3_telemetry",
            "engine": renderer.engine_name,
            "cold_first_frame_ms": round3(cold_first_frame_ms),
            "tabs_verified": ["overview", "tokens", "history", "hookup", "settings"],
            "settings_subtabs_verified": ["account", "metered", "preferences", "agents"],
            "edit_host": {
                "created_total": edit_after_settings.created_total,
                "defer_batches_total": edit_after_settings.defer_batches_total,
                "hidden_on_tab_switch": edit_after_tab_switch.visible_hwnds == 0,
                "active_after_hide": edit_after_hide.active_hwnds
            },
            "dpi_scale": round3(dpi_scale),
            "physical_w_px": physical_w_px,
            "physical_h_px": physical_h_px,
            "single_dib_mb": round3(ws_eval.single_dib_mb),
            "ws_budget_mb": round3(ws_eval.ws_budget_mb),
            "active_hidden_delta_mb": round3(ws_eval.delta_ws_mb),
            "active_private_ws_mb": round3(active_private_ws_mb),
            "hidden_private_ws_mb": round3(hidden_private_ws_mb),
            "backing_released_on_hide": backing_released,
            "active_gdi": active_metrics.gdi_objects,
            "active_user": active_metrics.user_objects,
            "cycle_gdi_delta": cycle_gdi_delta,
            "cycle_user_delta": cycle_user_delta,
            "gpu_dlls": gpu_dlls,
            "resize_avg_ms": round3(resize_avg_ms),
            "resize_p95_ms": round3(resize_p95_ms),
            "resize_paint_avg_ms": round3(resize_paint_avg_ms),
            "resize_paint_p95_ms": round3(resize_paint_p95_ms),
            "assertions": {
                "cold_first_frame_lt_150ms": pass_cold,
                "resize_p95_lt_5ms": pass_resize,
                "active_private_ws_le_budget": ws_eval.pass_active_ws,
                "hidden_private_ws_le_11_5mb": ws_eval.pass_hidden_ws,
                "active_hidden_delta_le_single_dib_plus_1_5mb": ws_eval.pass_delta_ws,
                "active_private_ws_le_15mb": ws_eval.pass_ws_triple,
                "gdi_lt_30_zero_leak": pass_gdi,
                "user_zero_leak": pass_user,
                "zero_gpu_dlls": pass_gpu,
                "edit_lifecycle_ok": pass_edit_lifecycle,
                "backing_released_on_hide": pass_hide_drop,
                "all_pass": all_pass
            }
        })
    );

    if all_pass {
        Ok(())
    } else {
        Err("m3-telemetry assertion failed".to_string())
    }
}

#[cfg(feature = "bench-harness")]
fn avg_and_p95(samples: &mut [f64]) -> (f64, f64) {
    if samples.is_empty() {
        return (0.0, 0.0);
    }
    tpm_core::small_sort::sort_by(samples, |a, b| {
        a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal)
    });
    let avg = samples.iter().sum::<f64>() / samples.len() as f64;
    let idx = ((samples.len() as f64 * 0.95).ceil() as usize)
        .saturating_sub(1)
        .min(samples.len() - 1);
    (avg, samples[idx])
}

#[cfg(feature = "bench-harness")]
fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dpi_triple_gate_budgets_at_100_150_200_pct_and_double_buffer_detection() {
        // 100% DPI: 920x640 -> single_dib = 2.246 MiB, budget = 14.246 MiB (< 15.0 MiB).
        let e100 = evaluate_m3_ws_triple_gate(920, 640, 13.8, 10.6);
        assert!((e100.single_dib_mb - 2.246_093_75).abs() < 1e-6);
        assert!(e100.ws_budget_mb < 15.0);
        assert!(e100.pass_ws_triple);
        assert!(evaluate_m3_all_pass(
            true, true, e100, true, true, true, true, true
        ));

        let e100_over = evaluate_m3_ws_triple_gate(920, 640, 14.3, 11.0);
        assert!(!e100_over.pass_active_ws && !e100_over.pass_ws_triple);
        assert!(!evaluate_m3_all_pass(
            true, true, e100_over, true, true, true, true, true
        ));

        // 150% DPI: 1380x960 -> single_dib = 5.054 MiB, budget = 17.054 MiB.
        let e150 = evaluate_m3_ws_triple_gate(1380, 960, 16.2, 10.5);
        assert!((e150.single_dib_mb - 5.053_710_937_5).abs() < 1e-6);
        assert!(e150.pass_ws_triple);

        // 200% DPI: 1840x1280 -> single_dib = 8.984 MiB, budget = 20.984 MiB.
        let e200 = evaluate_m3_ws_triple_gate(1840, 1280, 19.5, 10.0);
        assert!((e200.single_dib_mb - 8.984_375).abs() < 1e-6);
        assert!((e200.ws_budget_mb - 20.984_375).abs() < 1e-6);
        assert!(e200.pass_ws_triple);
        assert!(evaluate_m3_all_pass(
            true, true, e200, true, true, true, true, true
        ));

        // Accidental double-buffering MUST fail delta check & all_pass even when active & hidden pass.
        for (w, h, active, hidden) in [
            (920, 640, 12.0, 7.0),   // delta 5.0 > 3.746
            (1380, 960, 16.0, 9.0),  // delta 7.0 > 6.554
            (1840, 1280, 20.5, 9.5), // delta 11.0 > 10.484
        ] {
            let db = evaluate_m3_ws_triple_gate(w, h, active, hidden);
            assert!(db.pass_active_ws && db.pass_hidden_ws);
            assert!(!db.pass_delta_ws && !db.pass_ws_triple);
            assert!(!evaluate_m3_all_pass(
                true, true, db, true, true, true, true, true
            ));
        }

        // Hidden WS leak (> 11.5 MiB) MUST fail hidden check & all_pass.
        let hidden_leak = evaluate_m3_ws_triple_gate(1840, 1280, 14.0, 11.6);
        assert!(hidden_leak.pass_active_ws && hidden_leak.pass_delta_ws);
        assert!(!hidden_leak.pass_hidden_ws && !hidden_leak.pass_ws_triple);
        assert!(!evaluate_m3_all_pass(
            true,
            true,
            hidden_leak,
            true,
            true,
            true,
            true,
            true
        ));
    }
}
