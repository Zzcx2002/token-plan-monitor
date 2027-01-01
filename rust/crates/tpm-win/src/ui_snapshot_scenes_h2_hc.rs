#![forbid(unsafe_code)]

//! Wave H2 Stage 2 HC_LIGHT & HC_DARK diff-only preview scenes (`#5..#6`, split for `<= 600 LOC`).

use crate::main_window::chrome;
use crate::main_window::controls::{
    push_text, push_text_centered, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::settings::components::{
    draw_badge_pill, draw_collapsible_header, draw_toggle_switch, draw_vault_edit_field, BadgeTone,
    VaultEditMeta,
};
use crate::main_window::tab_overview::overview_offline::amber_pill_colors;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::palette_presets::{
    resolve_disabled_primary_btn_colors, resolve_palette_preset, PaletteFrameGuard,
};
use crate::render::surface_tokens::{rgba_color, BotBadgeTokens, SoftMainTokens};
use crate::state::ViewState;
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::surfaces::card_tooltip::paint_surface_hover_tooltip;
use crate::surfaces::snapshot_hooks::{
    render_hover_snapshot, render_island_menu_snapshot, render_island_snapshot,
    render_menu_snapshot, RawSurfaceFrame,
};
use crate::surfaces::{
    dib_pixmap_mut, fill_active_rect, flush_text_rows, hex_rgb, SharedRenderer, SurfaceBacking,
    TextRow,
};
use crate::ui_snapshot_scenes_r11::r11_rich_state;
use crate::win32_sys::dwrite::TextRole;

pub(super) fn scene_hc_light_controls_and_pills(
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (w, h, scale) = (960u32, 700u32, 1.0f32);
    let _guard = PaletteFrameGuard::enter(PaletteId::Hc);
    let pal = resolve_palette_preset(false, PaletteId::Hc);
    let soft = SoftMainTokens::resolve(false);
    let bt = BotBadgeTokens::resolve(false);
    let (amber_bg, amber_fg) = amber_pill_colors(false);
    let (dis_bg, dis_fg) = resolve_disabled_primary_btn_colors(false, PaletteId::Hc);

    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w, h, hex_rgb(pal.surface));
    let mut texts: Vec<TextBufItem> = Vec::with_capacity(64);
    let mut hits: Vec<HitRegion> = Vec::with_capacity(24);
    let mut edits = Vec::new();

    push_text(
        &mut texts,
        "HC_LIGHT 控件与胶囊高对比度验收（HIG-21/23/24 · D4-P1-13）",
        24.0,
        18.0,
        900.0,
        24.0,
        TextRole::BodyBold,
        16.0,
        pal.text,
    );
    fill_rounded_rect(
        &mut pm,
        24.0,
        54.0,
        912.0,
        622.0,
        12.0,
        hex_color(pal.card_top, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        24.0,
        54.0,
        912.0,
        622.0,
        12.0,
        1.0,
        rgba_color(soft.border),
    );
    // Matching 584dp sub-container aligned flush with collapsible header top edge (`C-WIN-04c`).
    fill_rounded_rect(
        &mut pm,
        36.0,
        68.0,
        584.0,
        42.0,
        8.0,
        hex_color(pal.surface, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        36.0,
        68.0,
        584.0,
        42.0,
        8.0,
        1.0,
        rgba_color(soft.border),
    );

    let _ = draw_collapsible_header(
        &mut pm,
        &mut texts,
        &mut hits,
        "h2_hc_narrow_sec",
        48.0,
        68.0,
        560.0,
        "非常长的折叠标题用于验证窄屏自右向左预算分配不重叠",
        Some("摘要 12 项已启用"),
        Some(("已启用", BadgeTone::Success)),
        false,
        scale,
        pal,
    );
    let _ = draw_toggle_switch(
        &mut pm,
        &mut texts,
        &mut hits,
        44.0,
        124.0,
        260.0,
        "关闭开关（#5E626E 轨道）",
        false,
        HitAction::None,
        scale,
        pal,
    );
    let _ = draw_toggle_switch(
        &mut pm,
        &mut texts,
        &mut hits,
        330.0,
        124.0,
        220.0,
        "开启开关（HC_LIGHT）",
        true,
        HitAction::None,
        scale,
        pal,
    );
    fill_rounded_rect(
        &mut pm,
        580.0,
        124.0,
        148.0,
        30.0,
        8.0,
        hex_color(dis_bg, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        580.0,
        124.0,
        148.0,
        30.0,
        8.0,
        1.0,
        rgba_color(soft.border),
    );
    push_text_centered(
        &mut texts,
        "禁用主按钮",
        584.0,
        131.0,
        140.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        dis_fg,
    );
    fill_rounded_rect(
        &mut pm,
        742.0,
        124.0,
        148.0,
        30.0,
        8.0,
        hex_color(pal.card_top, 255),
    );
    stroke_rounded_rect(
        &mut pm,
        742.0,
        124.0,
        148.0,
        30.0,
        8.0,
        1.0,
        hex_color(pal.sec_btn_border, 255),
    );
    push_text_centered(
        &mut texts,
        "禁用次按钮",
        746.0,
        131.0,
        140.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        pal.sec_btn_disabled_fg,
    );

    let mut px = 44.0;
    for (lbl, tone) in [
        ("成功态 #094A22", BadgeTone::Success),
        ("警告态", BadgeTone::Warning),
        ("错误态", BadgeTone::Error),
        ("信息态", BadgeTone::Info),
        ("弱化态", BadgeTone::Muted),
    ] {
        px += draw_badge_pill(&mut pm, &mut texts, px, 178.0, lbl, tone, scale, pal) + 10.0;
    }
    fill_rounded_rect(&mut pm, 44.0, 222.0, 112.0, 26.0, 13.0, amber_bg);
    stroke_rounded_rect(
        &mut pm,
        44.0,
        222.0,
        112.0,
        26.0,
        13.0,
        1.0,
        hex_color("#6B2F04", 255),
    );
    push_text_centered(
        &mut texts,
        "重置待确认",
        48.0,
        227.0,
        104.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        amber_fg,
    );
    fill_rounded_rect(&mut pm, 170.0, 222.0, 68.0, 26.0, 13.0, rgba_color(bt.bg));
    stroke_rounded_rect(
        &mut pm,
        170.0,
        222.0,
        68.0,
        26.0,
        13.0,
        1.0,
        rgba_color(bt.fg),
    );
    push_text_centered(
        &mut texts,
        "Bot",
        174.0,
        227.0,
        60.0,
        16.0,
        TextRole::BodyBold,
        11.0,
        bt.fg_hex,
    );
    fill_rounded_rect(
        &mut pm,
        256.0,
        218.0,
        240.0,
        32.0,
        6.0,
        hex_color("#E6EEFF", 255),
    );
    stroke_rounded_rect(
        &mut pm,
        256.0,
        218.0,
        240.0,
        32.0,
        6.0,
        1.0,
        rgba_color(soft.border),
    );
    push_text(
        &mut texts,
        "下拉选中项（#083EA0 / #E6EEFF）",
        266.0,
        226.0,
        220.0,
        18.0,
        TextRole::BodyBold,
        11.0,
        "#083EA0",
    );

    let _ = draw_vault_edit_field(
        &mut pm,
        &mut texts,
        &mut hits,
        &mut edits,
        101,
        "已保存推理密钥（HC AAA 徽章）",
        "",
        "已存凭据管理器",
        VaultEditMeta {
            saved: true,
            masked_hint: Some("ab12...9f0e"),
            clear_slot_kind: Some(1),
            clear_armed: false,
            vault_error_zh: None,
        },
        44.0,
        282.0,
        540.0,
        true,
        None,
        0.0,
        0.0,
        640.0,
        scale,
        pal,
    );
    let _ = draw_vault_edit_field(
        &mut pm,
        &mut texts,
        &mut hits,
        &mut edits,
        102,
        "凭据读取失败示例（绝不折叠为“未保存”）",
        "",
        "请输入对应服务商 API Key",
        VaultEditMeta {
            saved: false,
            masked_hint: None,
            clear_slot_kind: None,
            clear_armed: false,
            vault_error_zh: Some("WinCred 读取失败：拒绝访问"),
        },
        44.0,
        406.0,
        540.0,
        true,
        None,
        0.0,
        0.0,
        700.0,
        scale,
        pal,
    );
    let _ = draw_vault_edit_field(
        &mut pm,
        &mut texts,
        &mut hits,
        &mut edits,
        103,
        "按量 API Key 占位符示例（HIG-20）",
        "",
        crate::main_window::settings::page_hookup_banners::metered_key_placeholder("deepseek"),
        VaultEditMeta::default(),
        44.0,
        542.0,
        540.0,
        true,
        None,
        0.0,
        0.0,
        700.0,
        scale,
        pal,
    );

    let empty_settings = crate::main_window::settings::SettingsState::default();
    crate::main_window::snapshot_hooks::draw_edit_placeholders(
        &mut pm,
        &mut texts,
        &edits,
        &empty_settings,
        0.0,
        0.0,
        h as f32,
        scale,
        pal,
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    crate::surfaces::snapshot_hooks::extract_frame(&backing, true)
}

pub(super) fn scene_hc_dark_nonmain_surfaces(
    dark_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let mut st = r11_rich_state(dark_base, true, PaletteId::Hc, DashboardDensity::Bento);
    st.theme_pref = "dark".to_string();
    let _guard = PaletteFrameGuard::enter(PaletteId::Hc);

    let (_, _, menu_f) = render_menu_snapshot(&st, renderer, true, true, Some(1), 100)?;
    let (_, _, isl_menu_f) = render_island_menu_snapshot(&st, renderer, true, true, Some(1), 100)?;
    let (_, _, hover_f) = render_hover_snapshot(&st, renderer, 100)?;
    let (_, _, island_f) = render_island_snapshot(&st, renderer, true, true, false, 100)?;

    let top_y = 62u32;
    let top_bottom = top_y + menu_f.height.max(isl_menu_f.height).max(hover_f.height);
    let island_lbl_y = top_bottom + 24;
    let island_y = island_lbl_y + 22;
    let island_x = 24u32;
    let tip_x = island_x + island_f.width + 40;
    let w = 1040u32.max(640 + hover_f.width + 24);
    let h = (island_y + island_f.height + 32).max(920);
    let scale = 1.0f32;
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w, h, (0x0B, 0x0C, 0x0F));

    blit_bgra_over(&mut pm, &menu_f, 24, top_y);
    blit_bgra_over(&mut pm, &isl_menu_f, 340, top_y);
    blit_bgra_over(&mut pm, &hover_f, 640, top_y);
    blit_bgra_over(&mut pm, &island_f, island_x, island_y);

    let mut rows: Vec<TextRow> = vec![
        (
            "HC_DARK 非主窗口实线边框（#8E94A4）与悬浮胶囊（#9AA0B0 / #14161B）".to_string(),
            24.0,
            18.0,
            (w - 48) as f32,
            TextRole::BodyBold,
            15.0,
            (0xFF, 0xFF, 0xFF),
        ),
        (
            "托盘右键菜单".to_string(),
            24.0,
            40.0,
            260.0,
            TextRole::Body,
            12.0,
            (0xCF, 0xD6, 0xE4),
        ),
        (
            "悬浮胶囊右键菜单".to_string(),
            340.0,
            40.0,
            260.0,
            TextRole::Body,
            12.0,
            (0xCF, 0xD6, 0xE4),
        ),
        (
            "悬停预览浮窗".to_string(),
            640.0,
            40.0,
            300.0,
            TextRole::Body,
            12.0,
            (0xCF, 0xD6, 0xE4),
        ),
        (
            "展开态悬浮胶囊（E-Glass Deep + #9AA0B0）".to_string(),
            island_x as f32,
            island_lbl_y as f32,
            420.0,
            TextRole::Body,
            12.0,
            (0xCF, 0xD6, 0xE4),
        ),
        (
            "卡片工具提示".to_string(),
            tip_x as f32,
            island_lbl_y as f32,
            300.0,
            TextRole::Body,
            12.0,
            (0xCF, 0xD6, 0xE4),
        ),
    ];
    paint_surface_hover_tooltip(
        &mut pm,
        &mut rows,
        "HC_DARK 卡片工具提示（#1D1E24 / #8E94A4）",
        (tip_x + 8) as f32,
        (island_y + 44) as f32,
        w as f32,
        h as f32,
        0.0,
        scale,
        true,
    );

    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    flush_text_rows(dib, renderer.dwrite.as_ref(), &rows, 0, scale);
    crate::surfaces::snapshot_hooks::extract_frame(&backing, true)
}

fn blit_bgra_over(dst: &mut tiny_skia::PixmapMut<'_>, src: &RawSurfaceFrame, dx: u32, dy: u32) {
    let (dw, dh) = (dst.width(), dst.height());
    let data = dst.data_mut();
    for sy in 0..src.height {
        let ty = dy + sy;
        if ty >= dh {
            break;
        }
        for sx in 0..src.width {
            let tx = dx + sx;
            if tx >= dw {
                break;
            }
            let si = ((sy * src.width + sx) * 4) as usize;
            let (sb, sg, sr, sa) = (
                src.bgra[si],
                src.bgra[si + 1],
                src.bgra[si + 2],
                src.bgra[si + 3],
            );
            let a = if src.opaque { 255 } else { sa };
            if a == 0 {
                continue;
            }
            let di = ((ty * dw + tx) * 4) as usize;
            let inv = 255u16 - u16::from(a);
            if src.opaque || a == 255 {
                data[di..di + 4].copy_from_slice(&[sr, sg, sb, 255]);
            } else {
                data[di] = sr.saturating_add(((u16::from(data[di]) * inv + 127) / 255) as u8);
                data[di + 1] =
                    sg.saturating_add(((u16::from(data[di + 1]) * inv + 127) / 255) as u8);
                data[di + 2] =
                    sb.saturating_add(((u16::from(data[di + 2]) * inv + 127) / 255) as u8);
                data[di + 3] = 255;
            }
        }
    }
}
