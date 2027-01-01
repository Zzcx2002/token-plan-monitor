#![forbid(unsafe_code)]

//! Scene rendering functions for the 3-window concurrent benchmark (`bench.rs`).

use tiny_skia::{Color, Pixmap};
use tpm_core::presentation::{
    adaptive_ring_card_layout, headroom_level, parse_hex_rgb, HeadroomLevel, SemanticPalette,
    DARK_PALETTE, LIGHT_PALETTE,
};

use crate::bench::SurfaceSlot;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{
    compute_card_stack_layout, draw_card, draw_progress_bar, draw_quota_ring,
    draw_titlebar_controls, hex_color, ControlState,
};
use crate::render::icons::{draw_branch_rail, draw_phase_icon, draw_snap_indicator, PhaseIconKind};
use crate::win32_sys::dwrite::{DWriteEngine, TextDrawItem, TextRole};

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

pub(crate) fn render_all(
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

pub(crate) fn render_main_frame(
    slot: &mut SurfaceSlot,
    dwrite: Option<&DWriteEngine>,
    icons: &BrandIconPool,
    frame: usize,
) -> Result<(), String> {
    let (aw, ah) = (slot.active_w, slot.active_h);
    draw_main_skia(&mut slot.pm, aw, ah, icons, frame);
    slot.dib
        .copy_from_rgba_premul_strided(slot.pm.data(), slot.pm.width(), aw, ah);
    draw_main_text(slot, aw as f32, ah as f32, dwrite);
    slot.present_opaque()
}

fn draw_main_skia(pm: &mut Pixmap, aw: u32, ah: u32, icons: &BrandIconPool, frame: usize) {
    let (w, h) = (aw as f32, ah as f32);
    let pal: &SemanticPalette = &DARK_PALETTE;
    clear_active_rect(pm, aw, ah, hex_color(pal.surface, 255));
    let mut view = pm.as_mut();
    let close_st = if frame.is_multiple_of(10) {
        ControlState::Hover
    } else {
        ControlState::Normal
    };
    draw_titlebar_controls(
        &mut view,
        w,
        1.0,
        pal,
        true,
        true,
        true,
        ControlState::Normal,
        ControlState::Normal,
        close_st,
        ControlState::Normal,
    );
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

fn draw_main_text(slot: &mut SurfaceSlot, w: f32, h: f32, dwrite: Option<&DWriteEngine>) {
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
                centered: false,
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
    let (aw, ah) = (slot.active_w, slot.active_h);
    let (w, h) = (aw as f32, ah as f32);
    let pal: &SemanticPalette = &LIGHT_PALETTE;
    clear_active_rect(&mut slot.pm, aw, ah, hex_color(pal.surface, 255));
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
    slot.dib
        .copy_from_rgba_premul_strided(slot.pm.data(), slot.pm.width(), aw, ah);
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
                centered: false,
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
    let (aw, ah) = (slot.active_w, slot.active_h);
    let (w, h) = (aw as f32, ah as f32);
    let pal: &SemanticPalette = &DARK_PALETTE;
    clear_active_rect(&mut slot.pm, aw, ah, Color::TRANSPARENT);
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
            "Agent 悬浮胶囊 · Grayscale AA",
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
    slot.dib
        .copy_from_rgba_premul_strided(slot.pm.data(), slot.pm.width(), aw, ah);
    if dwrite.is_none() {
        let (tr, tg, tb) = parse_hex_rgb(pal.text).unwrap_or((245, 247, 250));
        let _ = slot.dib.draw_gdi_fallback_text_alpha(
            "Agent Island",
            36,
            24,
            12,
            (tr, tg, tb, 255),
            true,
        );
    }
    slot.dib.update_layered(slot.win.hwnd(), (500, 250), 255)
}

fn clear_active_rect(pm: &mut Pixmap, active_w: u32, active_h: u32, color: Color) {
    let rgba = color.to_color_u8();
    if rgba.alpha() == 0 {
        crate::surfaces::clear_active_rect(&mut pm.as_mut(), active_w, active_h);
        return;
    }
    if rgba.alpha() == 255 {
        crate::surfaces::fill_active_rect(
            &mut pm.as_mut(),
            active_w,
            active_h,
            (rgba.red(), rgba.green(), rgba.blue()),
        );
        return;
    }
    let stride = pm.width() as usize * 4;
    let w_bytes = (active_w.min(pm.width()) as usize) * 4;
    let h = active_h.min(pm.height()) as usize;
    let px_bytes = [rgba.red(), rgba.green(), rgba.blue(), rgba.alpha()];
    let data = pm.data_mut();
    for row in 0..h {
        let start = row * stride;
        for px in data[start..start + w_bytes].as_chunks_mut::<4>().0 {
            *px = px_bytes;
        }
    }
}
