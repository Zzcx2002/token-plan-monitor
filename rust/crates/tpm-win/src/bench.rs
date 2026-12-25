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
        let (cw, ch) = self.dib.capacity();
        if w > cw || h > ch {
            let gw = w.max(cw).saturating_add(127) & !127;
            let gh = h.max(ch).saturating_add(127) & !127;
            self.dib.resize(gw, gh)?;
            if gw > self.pm.width() || gh > self.pm.height() {
                self.pm = Pixmap::new(gw.max(self.pm.width()), gh.max(self.pm.height()))
                    .ok_or_else(|| "Pixmap resize failed".to_string())?;
            }
        }
        self.dib.resize(w, h)?;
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
    let _ = pump_messages();

    let dw = dwrite.as_ref();
    // Warm up steady-state frame rendering at initial size without pre-sizing across resize sweep.
    for i in 0..120usize {
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        if i.is_multiple_of(30) {
            let _ = pump_messages();
        }
    }
    let _ = pump_messages();

    let mut steady_ms = Vec::with_capacity(100);
    for i in 0..100usize {
        if i.is_multiple_of(20) {
            let _ = pump_messages();
        }
        let t0 = Instant::now();
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        steady_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }

    // Honest live resize sweep: starts small (320x200), grows to 640x720, shrinks back to 320x200.
    // Keeps `SetWindowPos` inside the strict `resize_p95_lt_5ms` gate.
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
    let _ = pump_messages();

    let pre = collect_process_metrics();
    for i in 0..500usize {
        render_all(&mut main, &mut card, &mut island, dw, icons, i)?;
        if i.is_multiple_of(50) {
            let _ = pump_messages();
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

/// Scroll latency, wheel-coalescing, and handle-drift benchmark (`tpm-win.exe --scroll-bench`).
/// Covers all 4 Main Tabs (`Overview`, `Tokens`, `History`, `Settings` subtabs `0..5`) at 100%
/// and 200% equivalent pixel dimensions (`scroll_frames = 60`).
pub fn run_scroll_bench() -> Result<(), String> {
    use crate::app_events::coalesce_events;
    use crate::main_window::MainWindowSurface;
    use crate::state::fixture_m3_view_state;
    use crate::state_m3::MainTab;
    use crate::surfaces::SharedRenderer;
    use crate::win32_sys::events::WindowEvent;

    let renderer = SharedRenderer::new();
    let state = fixture_m3_view_state(true);
    let mut mw = MainWindowSurface::new(40, 40, None, true)?;
    mw.open_tab_no_activate(MainTab::Overview, &state, &renderer)?;
    let _ = pump_messages();

    let tabs = [
        (MainTab::Overview, None),
        (MainTab::Tokens, None),
        (MainTab::History, None),
        (MainTab::Settings, Some(0usize)),
        (MainTab::Settings, Some(1usize)),
        (MainTab::Settings, Some(2usize)),
        (MainTab::Settings, Some(3usize)),
        (MainTab::Settings, Some(4usize)),
    ];

    // Warm up all tabs, Settings child EDIT pool, and DWrite layout cache at both sizes.
    for (ww, wh) in [(600u32, 600u32), (1200, 1200)] {
        mw.resize_px(ww, wh, &state, &renderer)?;
        for &(tab, sub) in &tabs {
            let _ = mw.switch_tab(tab, &state, &renderer);
            if let Some(si) = sub {
                let _ = mw.select_settings_subtab(si, &state, &renderer);
            }
            mw.on_mouse_wheel(-120, &state, &renderer);
        }
    }
    // Warm up the exact Settings subtab matching `measure_pass` exit (`59 % tabs.len()`) so
    // `edit_host` holds the same child EDIT HWND set at `pre` and `post`, then settle delayed
    // Win32 window/caret/IME teardown messages before sampling the `pre` USER handle baseline.
    let (end_tab, end_sub) = tabs[59 % tabs.len()];
    let _ = mw.switch_tab(end_tab, &state, &renderer);
    if let Some(si) = end_sub {
        let _ = mw.select_settings_subtab(si, &state, &renderer);
    }
    let _ = mw.switch_tab(MainTab::Overview, &state, &renderer);
    for _ in 0..8 {
        let _ = pump_messages();
    }

    let pre = collect_process_metrics();
    let mut measure_pass = |w_px: u32, h_px: u32| -> Result<Vec<f64>, String> {
        mw.resize_px(w_px, h_px, &state, &renderer)?;
        let mut samples = Vec::with_capacity(60);
        for i in 0..60usize {
            let (tab, sub) = tabs[i % tabs.len()];
            let _ = mw.switch_tab(tab, &state, &renderer);
            if let Some(si) = sub {
                let _ = mw.select_settings_subtab(si, &state, &renderer);
            }
            let delta = if (i / 10).is_multiple_of(2) {
                -120
            } else {
                120
            };
            let t0 = Instant::now();
            mw.on_mouse_wheel(delta, &state, &renderer);
            samples.push(t0.elapsed().as_secs_f64() * 1000.0);
        }
        Ok(samples)
    };

    let mut ms_100 = measure_pass(600, 600)?;
    let mut ms_200 = measure_pass(1200, 1200)?;
    let _ = mw.switch_tab(MainTab::Overview, &state, &renderer);
    for _ in 0..8 {
        let _ = pump_messages();
    }
    let post = collect_process_metrics();
    mw.hide();

    // 20-burst WM_MOUSEWHEEL coalescing check.
    let mut burst: Vec<(usize, WindowEvent)> = (0..20)
        .map(|_| (mw.hwnd_key(), WindowEvent::MouseWheel { delta: -120 }))
        .collect();
    coalesce_events(&mut burst);
    let wheel_burst_renders = burst
        .iter()
        .filter(|(_, e)| matches!(e, WindowEvent::MouseWheel { .. }))
        .count();

    let (avg_100, p95_100) = avg_and_p95(&mut ms_100);
    let (avg_200, p95_200) = avg_and_p95(&mut ms_200);
    let gdi_delta = post.gdi_objects as i64 - pre.gdi_objects as i64;
    let user_delta = post.user_objects as i64 - pre.user_objects as i64;
    let private_ws_mb = post.private_ws_bytes as f64 / (1024.0 * 1024.0);
    let gpu_dlls = find_gpu_dlls(&post.loaded_modules);

    let pass_100 = p95_100 <= 8.0;
    let pass_200 = p95_200 <= 16.0;
    let pass_burst = wheel_burst_renders <= 3;
    let pass_gdi = gdi_delta == 0;
    let pass_user = user_delta == 0;
    let pass_gpu = gpu_dlls.is_empty();
    let all_pass = pass_100 && pass_200 && pass_burst && pass_gdi && pass_user && pass_gpu;

    println!(
        "{}",
        json!({
            "bench": "scroll-bench",
            "scroll_frames": 60,
            "tabs_covered": 4,
            "settings_subtabs_covered": 5,
            "scroll_100_avg_ms": round3(avg_100),
            "scroll_100_p95_ms": round3(p95_100),
            "scroll_200_avg_ms": round3(avg_200),
            "scroll_200_p95_ms": round3(p95_200),
            "wheel_burst_in": 20,
            "wheel_burst_renders": wheel_burst_renders,
            "scroll_drift_gdi_delta": gdi_delta,
            "scroll_drift_user_delta": user_delta,
            "private_ws_mb": round3(private_ws_mb),
            "gdi_objects": post.gdi_objects,
            "user_objects": post.user_objects,
            "gpu_dlls": gpu_dlls,
            "assertions": {
                "dpi_100_p95_le_8ms": pass_100,
                "dpi_200_p95_le_16ms": pass_200,
                "wheel_burst_le_3": pass_burst,
                "scroll_drift_gdi_zero": pass_gdi,
                "scroll_drift_user_zero": pass_user,
                "zero_gpu_dlls": pass_gpu,
                "all_pass": all_pass
            }
        })
    );
    if all_pass {
        Ok(())
    } else {
        Err("scroll-bench assertion failed".to_string())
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
