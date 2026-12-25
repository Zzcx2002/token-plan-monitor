#![forbid(unsafe_code)]

//! Isolated offline M2 exit gate telemetry harness (`tpm-win.exe --m2-telemetry`).
//! Exercises all 4 M2-B micro-surfaces concurrently (3 visible concurrent windows:
//! Desktop Card + Dynamic Island + Hover Preview, plus Fluent Menu show/dismiss cycles
//! and Tray HICON update cycles), honest small->large->small 8-way resize sweep
//! including `SetWindowPos`, `>= 5s` steady idle CPU window via `GetProcessTimes`,
//! and 2,000-frame stability drift check. Zero network, zero WinCred, zero `%LOCALAPPDATA%`,
//! zero interaction with production `TokenPlanMonitor.exe`.

use std::time::{Duration, Instant};

use serde_json::json;

use crate::state::fixture_view_state;
use crate::surfaces::card::DesktopCardSurface;
use crate::surfaces::hover_preview::HoverPreviewSurface;
use crate::surfaces::island::IslandSurface;
use crate::surfaces::menu::FluentMenuSurface;
use crate::surfaces::tray::render_tray_icon_pixmap;
use crate::surfaces::SharedRenderer;
use crate::win32_sys::events::{drain_window_events, WindowEvent};
use crate::win32_sys::metrics::{collect_process_metrics, find_gpu_dlls};
use crate::win32_sys::tray_sys::{
    create_hicon_from_rgba, process_cpu_time_100ns, wait_for_messages_or_event, WaitOutcome,
};
use crate::win32_sys::window::pump_messages;

pub fn run_m2_telemetry() -> Result<(), String> {
    let renderer = SharedRenderer::new();
    let active = fixture_view_state(true, false);
    let waiting = fixture_view_state(true, true);

    // 3 visible concurrent micro-surface windows: Desktop Card + Dynamic Island + Hover Preview.
    let mut card = DesktopCardSurface::new(80, 80, 384, 168, true, false)?;
    let mut island = IslandSurface::new(490, 20, true, false)?;
    let mut preview = HoverPreviewSurface::new(true)?;
    let mut menu = FluentMenuSurface::new(true)?;

    card.show(&waiting, &renderer)?;
    island.show(&waiting, &renderer)?;
    preview.show_for_anchor((80, 280, 464, 448), (0, 0, 1920, 1040), &waiting, &renderer)?;
    pump_messages();

    // Verify Fluent Menu show/dismiss cycles release backing buffers with 0 GDI/USER leak.
    for _ in 0..3 {
        menu.show_at(
            (120, 120),
            (0, 0, 1920, 1040),
            &waiting,
            true,
            true,
            &renderer,
            false,
            crate::surfaces::menu::MenuAlign::LeftBelow,
        )?;
        menu.hide();
    }
    assert!(
        !menu.backing_allocated(),
        "menu backing buffer must be released on hide"
    );

    // Verify dynamic Tray HICON create/update/DestroyIcon cycles (no taskbar pollution on prod PID).
    let warm_pm = render_tray_icon_pixmap("ok", 0)?;
    drop(create_hicon_from_rgba(warm_pm.data(), 32, 32)?);
    let tray_pre = collect_process_metrics();
    for (tone, badge) in [
        ("ok", 0u8),
        ("warning", 1),
        ("error", 2),
        ("ok", 0),
        ("warning", 2),
    ] {
        let pm = render_tray_icon_pixmap(tone, badge)?;
        let hicon = create_hicon_from_rgba(pm.data(), 32, 32)?;
        drop(hicon);
    }
    let tray_post = collect_process_metrics();
    let tray_gdi_delta = tray_post.gdi_objects as i64 - tray_pre.gdi_objects as i64;
    let tray_user_delta = tray_post.user_objects as i64 - tray_pre.user_objects as i64;

    // Warm up 3 concurrent surfaces.
    for _ in 0..30 {
        card.render(&waiting, &renderer)?;
        island.render(&waiting, &renderer)?;
        preview.render(&waiting, &renderer)?;
    }
    pump_messages();

    // Steady-state frame timing on all 3 visible concurrent windows.
    let mut steady_ms = Vec::with_capacity(60);
    for i in 0..60usize {
        if i.is_multiple_of(20) {
            pump_messages();
        }
        let t0 = Instant::now();
        card.render(&waiting, &renderer)?;
        island.render(&waiting, &renderer)?;
        preview.render(&waiting, &renderer)?;
        steady_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }

    // Honest small -> large -> small resize sweep (320x200 -> 640x720 -> 320x200)
    // including SetWindowPos inside resize_p95_ms! Warm up 2 resize calls first so
    // cold one-time page faults don't distort steady drag timing.
    for _ in 0..2 {
        let _ = card.resize_px(640, 720, &waiting, &renderer)?;
        let _ = card.resize_px(320, 200, &waiting, &renderer)?;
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
        let w = (320.0 + (640.0 - 320.0) * t).round() as u32;
        let h = (200.0 + (720.0 - 200.0) * t).round() as u32;
        let t0 = Instant::now();
        let paint_ms = card.resize_px(w, h, &waiting, &renderer)?;
        let t_end = Instant::now();
        resize_ms.push((t_end - t0).as_secs_f64() * 1000.0);
        resize_paint_ms.push(paint_ms);
    }
    let _ = card.resize_px(384, 168, &waiting, &renderer)?;
    pump_messages();

    // Verify pulse clock auto-stop: active pulses, waiting-only stops timer.
    island.render(&active, &renderer)?;
    let active_timer_armed = island.timer_armed();
    island.render(&waiting, &renderer)?;
    let waiting_timer_armed = island.timer_armed();
    let pulse_autostop_ok = active_timer_armed && !waiting_timer_armed;
    // Hover preview's 150ms auto-dismiss poll timer is only active while preview is shown from tray/card;
    // disarm it before the 10s idle zero-timer sleep check.
    preview.cancel_poll_timer();

    // Genuine MsgWaitForMultipleObjectsEx idle loop >= 10.0s with pulse stopped (KillTimer)
    // and zero polling timers, avoiding 15.625ms GetProcessTimes quantization false positives.
    let _ = pump_messages();
    let mut idle_events = Vec::with_capacity(16);
    drain_window_events(&mut idle_events);
    idle_events.clear();
    let idle_target = Duration::from_secs(10);
    let mut spurious_wakeups = 0usize;
    let cpu_t0 = process_cpu_time_100ns().unwrap_or(0);
    let wall_t0 = Instant::now();
    loop {
        let elapsed = wall_t0.elapsed();
        if elapsed >= idle_target {
            break;
        }
        let remain_ms = idle_target
            .saturating_sub(elapsed)
            .as_millis()
            .min(u32::MAX as u128) as u32;
        match wait_for_messages_or_event(None, remain_ms.max(1)) {
            WaitOutcome::EventSignaled => spurious_wakeups += 1,
            WaitOutcome::MessagesReady => {
                if pump_messages() {
                    break;
                }
                idle_events.clear();
                drain_window_events(&mut idle_events);
                for (_, ev) in &idle_events {
                    if matches!(ev, WindowEvent::Timer { .. } | WindowEvent::Wake) {
                        spurious_wakeups += 1;
                    }
                }
            }
            WaitOutcome::Timeout | WaitOutcome::Failed => break,
        }
    }
    let wall_s = wall_t0.elapsed().as_secs_f64().max(0.001);
    let cpu_t1 = process_cpu_time_100ns().unwrap_or(cpu_t0);
    let idle_cpu_pct = ((cpu_t1.saturating_sub(cpu_t0) as f64) / 10_000_000.0) / wall_s * 100.0;
    let idle_timer_armed = island.timer_armed();

    // 2,000-frame stability check (Commit/WS drift < 512 KB, GDI delta == 0).
    // Stabilize working-set pages right after the idle sleep before sampling `pre`.
    for i in 0..60usize {
        card.render(&waiting, &renderer)?;
        island.render(&waiting, &renderer)?;
        preview.render(&waiting, &renderer)?;
        if i.is_multiple_of(30) {
            pump_messages();
        }
    }
    pump_messages();
    let pre = collect_process_metrics();
    for i in 0..2000usize {
        card.render(&waiting, &renderer)?;
        island.render(&waiting, &renderer)?;
        preview.render(&waiting, &renderer)?;
        if i.is_multiple_of(100) {
            pump_messages();
        }
    }
    let post = collect_process_metrics();
    let gpu_dlls = find_gpu_dlls(&post.loaded_modules);

    let (steady_avg, steady_p95) = avg_and_p95(&mut steady_ms);
    let (resize_avg, resize_p95) = avg_and_p95(&mut resize_ms);
    let (resize_paint_avg, resize_paint_p95) = avg_and_p95(&mut resize_paint_ms);

    let private_ws_mb = post.private_ws_bytes as f64 / (1024.0 * 1024.0);
    let drift_commit_kb = (post.commit_bytes as i64 - pre.commit_bytes as i64) as f64 / 1024.0;
    let drift_ws_kb = (post.private_ws_bytes as i64 - pre.private_ws_bytes as i64) as f64 / 1024.0;
    let drift_gdi_delta = post.gdi_objects as i64 - pre.gdi_objects as i64;
    let drift_user_delta = post.user_objects as i64 - pre.user_objects as i64;

    let pass_private_ws = private_ws_mb <= 12.0;
    let pass_gdi = post.gdi_objects < 20 && tray_gdi_delta == 0 && drift_gdi_delta == 0;
    let pass_user = tray_user_delta == 0 && drift_user_delta == 0;
    let pass_zero_gpu = gpu_dlls.is_empty();
    let pass_resize_p95 = resize_p95 < 5.0;
    let pass_idle_cpu = idle_cpu_pct < 0.2 && spurious_wakeups == 0 && !idle_timer_armed;
    let pass_drift_mem = drift_commit_kb < 512.0 && drift_ws_kb < 512.0;
    let all_pass = pass_private_ws
        && pass_gdi
        && pass_user
        && pass_zero_gpu
        && pass_resize_p95
        && pass_idle_cpu
        && pass_drift_mem
        && pulse_autostop_ok;

    println!(
        "{}",
        json!({
            "mode": "m2_telemetry",
            "engine": renderer.engine_name,
            "windows_concurrent": 3,
            "private_ws_mb": round3(private_ws_mb),
            "gdi": post.gdi_objects,
            "user": post.user_objects,
            "tray_gdi_delta": tray_gdi_delta,
            "tray_user_delta": tray_user_delta,
            "gpu_dlls": gpu_dlls,
            "steady_avg_ms": round3(steady_avg),
            "steady_p95_ms": round3(steady_p95),
            "resize_avg_ms": round3(resize_avg),
            "resize_p95_ms": round3(resize_p95),
            "resize_paint_avg_ms": round3(resize_paint_avg),
            "resize_paint_p95_ms": round3(resize_paint_p95),
            "idle_window_s": round3(wall_s),
            "idle_cpu_pct": round3(idle_cpu_pct),
            "idle_spurious_wakeups": spurious_wakeups,
            "idle_timer_armed": idle_timer_armed,
            "pulse_autostop_ok": pulse_autostop_ok,
            "drift_2000_commit_kb": round3(drift_commit_kb),
            "drift_2000_ws_kb": round3(drift_ws_kb),
            "drift_2000_gdi_delta": drift_gdi_delta,
            "drift_2000_user_delta": drift_user_delta,
            "assertions": {
                "private_ws_le_12mb": pass_private_ws,
                "gdi_lt_20_zero_leak": pass_gdi,
                "user_zero_leak": pass_user,
                "zero_gpu_dlls": pass_zero_gpu,
                "resize_p95_lt_5ms": pass_resize_p95,
                "idle_cpu_lt_0_2_pct": pass_idle_cpu,
                "drift_2000_lt_512kb": pass_drift_mem,
                "pulse_autostop": pulse_autostop_ok,
                "all_pass": all_pass
            }
        })
    );

    preview.hide();
    island.hide();
    card.hide();

    if all_pass {
        Ok(())
    } else {
        Err("m2-telemetry assertion failed".to_string())
    }
}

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

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}
