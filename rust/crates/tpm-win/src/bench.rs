#![forbid(unsafe_code)]

//! Live 3-window concurrent rendering benchmark (`tpm-win.exe --render-bench`).
//!
//! 1. Opaque `DWMWCP_ROUND` main window (`420×600`, dark mode),
//! 2. Opaque `DWMWCP_ROUND` desktop card (`384×168`, light mode),
//! 3. `UpdateLayeredWindow(ULW_ALPHA)` transparent Agent Island overlay (`360×260`).

use std::time::Instant;

use serde_json::json;
use tiny_skia::Pixmap;
use tpm_core::presentation::{parse_hex_rgb, DARK_PALETTE, LIGHT_PALETTE};

use crate::bench_scenes::{render_all, render_main_frame};
use crate::render::brand_icons::BrandIconPool;
use crate::win32_sys::dib::{align_up_64, DibSurface};
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::dwrite::DWriteEngine;
use crate::win32_sys::metrics::{collect_process_metrics, find_gpu_dlls};
use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};

pub(crate) struct SurfaceSlot {
    pub(crate) win: Win32Window,
    pub(crate) dib: DibSurface,
    pub(crate) pm: Pixmap,
    pub(crate) active_w: u32,
    pub(crate) active_h: u32,
}

impl SurfaceSlot {
    fn new(spec: WindowSpec<'_>) -> Result<Self, String> {
        let w = spec.width.max(1) as u32;
        let h = spec.height.max(1) as u32;
        let win = Win32Window::create(&spec)?;
        win.show_no_activate();
        let dib = DibSurface::new(w, h)?;
        let (cw, ch) = (align_up_64(w), align_up_64(h));
        let pm = Pixmap::new(cw, ch).ok_or_else(|| "Pixmap::new failed".to_string())?;
        Ok(Self {
            win,
            dib,
            pm,
            active_w: w,
            active_h: h,
        })
    }

    fn resize(&mut self, w: u32, h: u32) -> Result<(), String> {
        self.win.resize(w as i32, h as i32);
        self.dib.resize(w, h)?;
        if w > self.pm.width() || h > self.pm.height() {
            let cw = align_up_64(w).max(self.pm.width());
            let ch = align_up_64(h).max(self.pm.height());
            self.pm = Pixmap::new(cw, ch).ok_or_else(|| "Pixmap resize failed".to_string())?;
        }
        self.active_w = w;
        self.active_h = h;
        Ok(())
    }

    pub(crate) fn present_opaque(&self) -> Result<(), String> {
        if let Some(dc) = self.win.get_dc() {
            let res = self.dib.blit_to(dc, 0, 0);
            self.win.release_dc(dc);
            res?;
        }
        Ok(())
    }
}

pub fn run_render_bench() -> Result<(), String> {
    let icons = BrandIconPool::global();
    let (dwrite, engine_name) = match DWriteEngine::try_new() {
        Ok(dw) => (Some(dw), "gdi_dib_dwrite"),
        Err(_) => (None, "gdi_dib_gdi"),
    };
    let anim_enabled = client_area_animations_enabled();

    let dark_bg = parse_hex_rgb(DARK_PALETTE.surface).unwrap_or((28, 30, 36));
    let dark_bd = parse_hex_rgb(DARK_PALETTE.border).unwrap_or((49, 53, 64));
    let light_bg = parse_hex_rgb(LIGHT_PALETTE.surface).unwrap_or((243, 244, 246));
    let light_bd = parse_hex_rgb(LIGHT_PALETTE.border).unwrap_or((216, 220, 227));

    let mut main = SurfaceSlot::new(WindowSpec {
        title: "TPM Main Bench",
        x: 60,
        y: 60,
        width: 420,
        height: 600,
        layered: false,
        tool_window: true,
        resizable: true,
        is_dark: true,
        surface_rgb: dark_bg,
        border_rgb: dark_bd,
        small_round: false,
    })?;
    let mut card = SurfaceSlot::new(WindowSpec {
        title: "TPM Card Bench",
        x: 500,
        y: 60,
        width: 384,
        height: 168,
        layered: false,
        tool_window: true,
        resizable: false,
        is_dark: false,
        surface_rgb: light_bg,
        border_rgb: light_bd,
        small_round: false,
    })?;
    let mut island = SurfaceSlot::new(WindowSpec {
        title: "TPM Island Bench",
        x: 500,
        y: 250,
        width: 360,
        height: 260,
        layered: true,
        tool_window: true,
        resizable: false,
        is_dark: true,
        surface_rgb: dark_bg,
        border_rgb: dark_bd,
        small_round: false,
    })?;
    pump_messages();

    let dw = dwrite.as_ref();
    // Pre-size main backing buffers once across the resize sweep range so steady-state warmup
    // stabilizes all font/DWM/DIB allocations before drift measurement.
    main.resize(540, 640)?;
    main.resize(420, 600)?;
    for i in 0..120usize {
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        if i.is_multiple_of(30) {
            pump_messages();
        }
    }
    pump_messages();

    let mut steady_ms = Vec::with_capacity(100);
    for i in 0..100usize {
        if i.is_multiple_of(20) {
            pump_messages();
        }
        let t0 = Instant::now();
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        steady_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }

    // Full live resize benchmark: keeps `SetWindowPos` inside the strict `resize_p95_lt_5ms` gate.
    let mut resize_ms = Vec::with_capacity(60);
    let mut resize_paint_ms = Vec::with_capacity(60);
    for i in 0..60usize {
        let w = 380 + ((i * 7) % 160) as u32;
        let h = 520 + ((i * 5) % 120) as u32;
        let t0 = Instant::now();
        main.resize(w, h)?;
        let t_paint = Instant::now();
        render_main_frame(&mut main, dw, icons, i)?;
        let t1 = Instant::now();
        resize_ms.push((t1 - t0).as_secs_f64() * 1000.0);
        resize_paint_ms.push((t1 - t_paint).as_secs_f64() * 1000.0);
    }

    main.resize(420, 600)?;
    for i in 0..20usize {
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
    }
    pump_messages();

    let pre = collect_process_metrics();
    for i in 0..500usize {
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        if i.is_multiple_of(50) {
            pump_messages();
        }
    }
    let post = collect_process_metrics();
    let gpu_dlls = find_gpu_dlls(&post.loaded_modules);

    let (steady_avg, steady_p95) = avg_and_p95(&mut steady_ms);
    let (resize_avg, resize_p95) = avg_and_p95(&mut resize_ms);
    let (resize_paint_avg, resize_paint_p95) = avg_and_p95(&mut resize_paint_ms);
    let private_ws_mb = post.private_ws_bytes as f64 / (1024.0 * 1024.0);
    let total_ws_mb = post.total_ws_bytes as f64 / (1024.0 * 1024.0);
    let commit_mb = post.commit_bytes as f64 / (1024.0 * 1024.0);
    let drift_gdi_delta = post.gdi_objects as i64 - pre.gdi_objects as i64;
    let drift_ws_kb = (post.private_ws_bytes as i64 - pre.private_ws_bytes as i64) as f64 / 1024.0;

    let pass_private_ws = private_ws_mb <= 12.0;
    let pass_gdi = post.gdi_objects < 20;
    let pass_zero_gpu = gpu_dlls.is_empty();
    let pass_resize_p95 = resize_p95 < 5.0;
    let pass_drift_gdi = drift_gdi_delta == 0;
    let all_pass =
        pass_private_ws && pass_gdi && pass_zero_gpu && pass_resize_p95 && pass_drift_gdi;

    println!(
        "{}",
        json!({
            "engine": engine_name,
            "windows": 3,
            "animations_enabled": anim_enabled,
            "brand_icons_loaded": icons.len(),
            "brand_icons_decoded_bytes": icons.decoded_bytes(),
            "private_ws_mb": round3(private_ws_mb),
            "total_ws_mb": round3(total_ws_mb),
            "commit_mb": round3(commit_mb),
            "gdi_objects": post.gdi_objects,
            "user_objects": post.user_objects,
            "dll_count": post.loaded_modules.len(),
            "gpu_dlls": gpu_dlls,
            "steady_frames": 100,
            "steady_avg_ms": round3(steady_avg),
            "steady_p95_ms": round3(steady_p95),
            "resize_frames": 60,
            "resize_avg_ms": round3(resize_avg),
            "resize_p95_ms": round3(resize_p95),
            "resize_paint_avg_ms": round3(resize_paint_avg),
            "resize_paint_p95_ms": round3(resize_paint_p95),
            "drift_500_gdi_delta": drift_gdi_delta,
            "drift_500_private_ws_delta_kb": round3(drift_ws_kb),
            "assertions": {
                "private_ws_le_12mb": pass_private_ws,
                "gdi_lt_20": pass_gdi,
                "zero_gpu_dlls": pass_zero_gpu,
                "resize_p95_lt_5ms": pass_resize_p95,
                "drift_500_gdi_zero": pass_drift_gdi,
                "all_pass": all_pass
            }
        })
    );
    if all_pass {
        Ok(())
    } else {
        Err("render-bench assertion failed".to_string())
    }
}

fn avg_and_p95(samples: &mut [f64]) -> (f64, f64) {
    if samples.is_empty() {
        return (0.0, 0.0);
    }
    samples.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let avg = samples.iter().sum::<f64>() / samples.len() as f64;
    let idx = ((samples.len() as f64 * 0.95).ceil() as usize)
        .saturating_sub(1)
        .min(samples.len() - 1);
    (avg, samples[idx])
}

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}
