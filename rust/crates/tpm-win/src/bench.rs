#![forbid(unsafe_code)]

//! Live 3-window concurrent rendering benchmark (`tpm-win.exe --render-bench`).
//!
//! 1. Opaque `DWMWCP_ROUND` main window (`420×600`, dark mode),
//! 2. Opaque `DWMWCP_ROUND` desktop card (`384×168`, light mode),
//! 3. `UpdateLayeredWindow(ULW_ALPHA)` transparent Agent Island overlay (`360×260`).

use std::time::Instant;

use serde_json::json;
use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::{
    adaptive_ring_card_layout, headroom_level, parse_hex_rgb, HeadroomLevel, SemanticPalette,
    DARK_PALETTE, LIGHT_PALETTE,
};

use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{
    compute_card_stack_layout, draw_card, draw_progress_bar, draw_quota_ring,
    draw_titlebar_controls, hex_color, ControlState,
};
use crate::render::icons::{draw_branch_rail, draw_phase_icon, draw_snap_indicator, PhaseIconKind};
use crate::win32_sys::dib::DibSurface;
use crate::win32_sys::dwm::client_area_animations_enabled;
use crate::win32_sys::dwrite::{DWriteEngine, TextDrawItem, TextRole};
use crate::win32_sys::metrics::{collect_process_metrics, find_gpu_dlls};
use crate::win32_sys::window::{pump_messages, Win32Window, WindowSpec};

const SAMPLE_LINES: &[(&str, &str, f64, &str)] = &[
    (
        "Claude Code",
        "5 小时剩余 82.4% · 稳定",
        82.4,
        "claude_code",
    ),
    ("Codex", "每周剩余 46.2% · 平稳", 46.2, "codex"),
    (
        "Antigravity",
        "5 小时剩余 24.8% · 偏紧",
        24.8,
        "antigravity",
    ),
    ("OpenClaw", "待确认 8.5% · 暗底微底托", 8.5, "openclaw"),
    ("MiMo Code", "Token 1,284,920 · 正常", 72.0, "xiaomi_mimo"),
    ("Cursor", "会话运行中 · 2 子任务", 64.0, "cursor"),
    ("OpenCode", "等待输入 · 0.0% 脉冲", 58.0, "opencode"),
    (
        "Gemini CLI",
        "今日估算 $1.42 · 缓存 68%",
        51.0,
        "gemini_cli",
    ),
    ("Hermes", "官方账单 $3.18 · 已对账", 44.0, "hermes"),
    ("Kimi", "每周剩余 35.0% · 正常", 35.0, "kimi"),
    ("Orca", "已融合 14 家 Agent 状态", 78.0, "orca"),
    ("Windsurf", "延迟 12.4 ms · tnum 对齐", 88.0, "windsurf"),
];

struct SurfaceSlot {
    win: Win32Window,
    dib: DibSurface,
    pm: Pixmap,
}

impl SurfaceSlot {
    fn new(spec: WindowSpec<'_>) -> Result<Self, String> {
        let w = spec.width.max(1) as u32;
        let h = spec.height.max(1) as u32;
        let win = Win32Window::create(&spec)?;
        win.show_no_activate();
        let dib = DibSurface::new(w, h)?;
        let pm = Pixmap::new(w, h).ok_or_else(|| "Pixmap::new failed".to_string())?;
        Ok(Self { win, dib, pm })
    }

    fn resize(&mut self, w: u32, h: u32) -> Result<(), String> {
        self.win.resize(w as i32, h as i32);
        self.dib.resize(w, h)?;
        if self.pm.width() != w || self.pm.height() != h {
            self.pm = Pixmap::new(w, h).ok_or_else(|| "Pixmap resize failed".to_string())?;
        }
        Ok(())
    }

    fn present_opaque(&self) -> Result<(), String> {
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
    render_all(&mut main, &mut card, &mut island, dw, icons, 0)?;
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

    let mut resize_ms = Vec::with_capacity(60);
    for i in 0..60usize {
        let w = 380 + ((i * 7) % 160) as u32;
        let h = 520 + ((i * 5) % 120) as u32;
        let t0 = Instant::now();
        main.resize(w, h)?;
        render_main_frame(&mut main, dw, icons, i)?;
        resize_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
    }

    main.resize(420, 600)?;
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

fn render_all(
    main: &mut SurfaceSlot,
    card: &mut SurfaceSlot,
    island: &mut SurfaceSlot,
    dwrite: Option<&DWriteEngine>,
    icons: &BrandIconPool,
    frame: usize,
) -> Result<(), String> {
    render_main_frame(main, dwrite, icons, frame)?;
    render_card_frame(card, dwrite, icons)?;
    render_island_frame(island, dwrite, icons)
}

fn render_main_frame(
    slot: &mut SurfaceSlot,
    dwrite: Option<&DWriteEngine>,
    icons: &BrandIconPool,
    frame: usize,
) -> Result<(), String> {
    draw_main_skia(slot, icons, frame);
    slot.dib.copy_from_rgba_premul(slot.pm.data());
    draw_main_text(slot, dwrite);
    slot.present_opaque()
}

fn draw_main_skia(slot: &mut SurfaceSlot, icons: &BrandIconPool, frame: usize) {
    let (w, h) = (slot.pm.width() as f32, slot.pm.height() as f32);
    let pal: &SemanticPalette = &DARK_PALETTE;
    slot.pm.fill(hex_color(pal.surface, 255));
    {
        let mut view = slot.pm.as_mut();
        let close_st = if frame.is_multiple_of(10) {
            ControlState::Hover
        } else {
            ControlState::Normal
        };
        draw_titlebar_controls(&mut view, w, 1.0, pal, true, close_st, ControlState::Normal);
        let boxes = compute_card_stack_layout(w, 12.0, 10.0, &[104.0, (h - 170.0).max(160.0)]);
        if let Some(top) = boxes.first() {
            let ty = top.y + 34.0;
            draw_card(
                &mut view,
                top.x,
                ty,
                top.w,
                top.h,
                14.0,
                hex_color(pal.card, 255),
                hex_color(pal.border, 255),
            );
            let pct = 18.0 + ((frame * 3) % 75) as f64;
            let lvl = headroom_level(100.0 - pct, "ok", "", 10.0);
            draw_quota_ring(
                &mut view,
                top.x + 56.0,
                ty + 52.0,
                64.0,
                6.0,
                pct,
                10.0,
                lvl,
                pal,
            );
            let bw = (top.w - 130.0).max(80.0);
            draw_progress_bar(
                &mut view,
                top.x + 112.0,
                ty + 46.0,
                bw,
                6.0,
                pct,
                10.0,
                lvl,
                pal,
            );
            draw_progress_bar(
                &mut view,
                top.x + 112.0,
                ty + 70.0,
                bw,
                6.0,
                34.0,
                10.0,
                HeadroomLevel::Steady,
                pal,
            );
        }
        if let Some(list) = boxes.get(1) {
            let (ly, lh) = (list.y + 34.0, (h - (list.y + 34.0) - 12.0).max(120.0));
            draw_card(
                &mut view,
                list.x,
                ly,
                list.w,
                lh,
                14.0,
                hex_color(pal.card, 255),
                hex_color(pal.border, 255),
            );
            for (idx, &(_, _, rem, icon_id)) in SAMPLE_LINES.iter().enumerate() {
                let ry = ly + 10.0 + idx as f32 * 30.0;
                if ry + 30.0 > ly + lh {
                    break;
                }
                icons.draw_into(&mut view, icon_id, true, list.x + 12.0, ry + 5.0, 18.0);
                let lvl = headroom_level(100.0 - rem, "ok", "", 10.0);
                draw_progress_bar(
                    &mut view,
                    list.x + list.w - 92.0,
                    ry + 11.0,
                    76.0,
                    5.0,
                    rem,
                    10.0,
                    lvl,
                    pal,
                );
            }
        }
    }
}

fn draw_main_text(slot: &mut SurfaceSlot, dwrite: Option<&DWriteEngine>) {
    let (w, h) = (slot.pm.width() as f32, slot.pm.height() as f32);
    let pal: &SemanticPalette = &DARK_PALETTE;
    let text_rgb = parse_hex_rgb(pal.text).unwrap_or((245, 247, 250));
    let muted_rgb = parse_hex_rgb(pal.muted).unwrap_or((147, 155, 169));
    if let Some(dw) = dwrite {
        let mut items = Vec::with_capacity(26);
        let push = |out: &mut Vec<_>, text, x, y, max_w, max_h, role, font_px, rgb| {
            out.push(TextDrawItem {
                text,
                x,
                y,
                max_w,
                max_h,
                role,
                font_px,
                rgb,
            });
        };
        push(
            &mut items,
            "Token Plan Monitor · 主窗口",
            14.0,
            8.0,
            w - 190.0,
            22.0,
            TextRole::BodyBold,
            13.0,
            text_rgb,
        );
        push(
            &mut items,
            "5h 剩余 82.4% · 128.4k",
            124.0,
            62.0,
            w - 150.0,
            22.0,
            TextRole::NumericBold,
            14.0,
            text_rgb,
        );
        for (idx, &(title, detail, _, _)) in SAMPLE_LINES.iter().enumerate() {
            let ry = 160.0 + idx as f32 * 30.0;
            if ry + 26.0 > h {
                break;
            }
            push(
                &mut items,
                title,
                48.0,
                ry + 2.0,
                96.0,
                20.0,
                TextRole::SubheadLatin,
                12.0,
                text_rgb,
            );
            push(
                &mut items,
                detail,
                148.0,
                ry + 3.0,
                (w - 250.0).max(40.0),
                18.0,
                TextRole::Numeric,
                11.0,
                muted_rgb,
            );
        }
        let _ = dw.draw_text_cleartype_batch(&mut slot.dib, &items);
    } else {
        slot.dib
            .draw_gdi_fallback_text("Token Plan Monitor", 14, 8, 13, text_rgb, true);
        for (idx, &(title, detail, _, _)) in SAMPLE_LINES.iter().enumerate() {
            let ry = 162 + idx as i32 * 30;
            if ry + 20 > h as i32 {
                break;
            }
            slot.dib.draw_gdi_fallback_text(
                &format!("{title} {detail}"),
                48,
                ry,
                12,
                muted_rgb,
                false,
            );
        }
    }
}

fn render_card_frame(
    slot: &mut SurfaceSlot,
    dwrite: Option<&DWriteEngine>,
    icons: &BrandIconPool,
) -> Result<(), String> {
    let (w, h) = (slot.pm.width() as f32, slot.pm.height() as f32);
    let pal: &SemanticPalette = &LIGHT_PALETTE;
    slot.pm.fill(hex_color(pal.surface, 255));
    let layout = adaptive_ring_card_layout(w as f64, h as f64, 2, true, false, false);
    {
        let mut view = slot.pm.as_mut();
        draw_card(
            &mut view,
            1.0,
            1.0,
            w - 2.0,
            h - 2.0,
            16.0,
            hex_color(pal.card, 255),
            hex_color(pal.border, 255),
        );
        icons.draw_into(&mut view, "volcengine", false, 14.0, 10.0, 16.0);
        for (idx, &cx) in layout.centers.iter().enumerate() {
            let rem = if idx == 0 { 76.0 } else { 22.0 };
            let lvl = headroom_level(100.0 - rem, "ok", "", 10.0);
            let cy = (layout.slot_top + layout.diameter * 0.5 + 8.0) as f32;
            draw_quota_ring(
                &mut view,
                cx as f32,
                cy,
                layout.diameter as f32,
                layout.stroke as f32,
                rem,
                10.0,
                lvl,
                pal,
            );
        }
    }
    slot.dib.copy_from_rgba_premul(slot.pm.data());
    let text_rgb = parse_hex_rgb(pal.text).unwrap_or((20, 23, 31));
    if let Some(dw) = dwrite {
        let _ = dw.draw_text_cleartype_batch(
            &mut slot.dib,
            &[TextDrawItem {
                text: "火山方舟 · Agent Plan",
                x: 36.0,
                y: 9.0,
                max_w: 240.0,
                max_h: 18.0,
                role: TextRole::BodyBold,
                font_px: 12.0,
                rgb: text_rgb,
            }],
        );
    } else {
        slot.dib
            .draw_gdi_fallback_text("Agent Plan", 36, 9, 12, text_rgb, true);
    }
    slot.present_opaque()
}

fn render_island_frame(
    slot: &mut SurfaceSlot,
    dwrite: Option<&DWriteEngine>,
    icons: &BrandIconPool,
) -> Result<(), String> {
    let (w, h) = (slot.pm.width() as f32, slot.pm.height() as f32);
    let pal: &SemanticPalette = &DARK_PALETTE;
    slot.pm.fill(Color::TRANSPARENT);
    {
        let mut view = slot.pm.as_mut();
        draw_card(
            &mut view,
            0.5,
            0.5,
            w - 1.0,
            h - 1.0,
            14.0,
            hex_color(pal.island_surface, 255),
            hex_color(pal.island_border, 255),
        );
        draw_snap_indicator(&mut view, w * 0.5, 6.0, 1.0, hex_color(pal.accent, 220));
        let (rail, bg) = (
            hex_color(pal.subagent_rail, 255),
            hex_color(pal.island_surface, 255),
        );
        let (wait_c, run_c) = (
            hex_color(pal.status_waiting_dot, 255),
            hex_color(pal.status_info_dot, 255),
        );
        for idx in 0..6usize {
            let ry = 22.0 + idx as f32 * 34.0;
            icons.draw_into(
                &mut view,
                if idx == 1 { "openclaw" } else { "orca" },
                true,
                12.0,
                ry + 7.0,
                18.0,
            );
            if idx == 2 || idx == 3 {
                draw_branch_rail(&mut view, 24.0, ry, 34.0, 1.0, idx == 3, rail);
            }
            let (kind, col) = if idx.is_multiple_of(2) {
                (PhaseIconKind::Waiting, wait_c)
            } else {
                (PhaseIconKind::Running, run_c)
            };
            draw_phase_icon(&mut view, w - 22.0, ry + 16.0, 10.0, kind, col, bg);
        }
    }
    if let Some(dw) = dwrite {
        let (tr, tg, tb) = parse_hex_rgb(pal.text).unwrap_or((245, 247, 250));
        let (pw, ph) = (slot.pm.width(), slot.pm.height());
        let _ = dw.draw_text_grayscale(
            slot.pm.data_mut(),
            pw,
            ph,
            "Agent 灵动岛 · Grayscale AA",
            36.0,
            24.0,
            280.0,
            22.0,
            TextRole::BodyBold,
            12.0,
            (tr, tg, tb, 255),
        );
        for idx in 0..5usize {
            let line = if idx == 0 {
                "OpenClaw · 等待中"
            } else {
                "Claude Code · 运行中 42.1%"
            };
            let _ = dw.draw_text_grayscale(
                slot.pm.data_mut(),
                pw,
                ph,
                line,
                48.0,
                62.0 + idx as f32 * 34.0,
                260.0,
                20.0,
                TextRole::Numeric,
                11.0,
                (tr, tg, tb, 255),
            );
        }
    }
    slot.dib.copy_from_rgba_premul(slot.pm.data());
    if dwrite.is_none() {
        let rgb = parse_hex_rgb(pal.text).unwrap_or((245, 247, 250));
        slot.dib
            .draw_gdi_fallback_text("Agent Island", 36, 24, 12, rgb, true);
    }
    slot.dib.update_layered(slot.win.hwnd(), (500, 250), 255)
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
