#![forbid(unsafe_code)]

//! Wave H3 C6 specimen strips composed below PNG #1, #4, and #5 to visually prove
//! empty-account Hero timeline hiding, `<340dp` sort button / `rw < 120dp` compact legend,
//! and disabled `"刷新中…"` + danger-red `"删除账号"` button semantics without dual focus rings.

use crate::main_window::bento_heatmap::render_bento_heatmap_with_currency;
use crate::main_window::bento_overview_hero::render_bento_hero;
use crate::main_window::chrome;
use crate::main_window::controls::{push_text, HitAction};
use crate::main_window::render_ctx::RenderCtx;
use crate::main_window::tab_overview::{render_overview_tab_with_pulse, OverviewTabState};
use crate::render::canvas::stroke_rounded_rect;
use crate::render::palette_presets::{resolve_palette_preset, PaletteFrameGuard};
use crate::render::surface_tokens::{rgba_color, SoftMainTokens};
use crate::state::ViewState;
use crate::state_dashboard::{DashboardDensity, PaletteId};
use crate::surfaces::snapshot_hooks::{extract_frame, RawSurfaceFrame};
use crate::surfaces::{dib_pixmap_mut, fill_active_rect, hex_rgb, SharedRenderer, SurfaceBacking};
use crate::ui_snapshot_scenes_r11::r11_rich_state;
use crate::win32_sys::dwrite::TextRole;

pub(crate) fn stack_frames_vertically(
    top: RawSurfaceFrame,
    bottom: RawSurfaceFrame,
) -> Result<RawSurfaceFrame, String> {
    if top.width != bottom.width {
        return Err(format!(
            "stack width mismatch: {} != {}",
            top.width, bottom.width
        ));
    }
    let mut bgra = Vec::with_capacity(top.bgra.len() + bottom.bgra.len());
    bgra.extend_from_slice(&top.bgra);
    bgra.extend_from_slice(&bottom.bgra);
    Ok(RawSurfaceFrame {
        width: top.width,
        height: top.height + bottom.height,
        bgra,
        opaque: true,
    })
}

fn blit_frame(dst: &mut RawSurfaceFrame, src: &RawSurfaceFrame, dx: u32, dy: u32) {
    let dst_stride = dst.width as usize * 4;
    let src_stride = src.width as usize * 4;
    for row in 0..src.height {
        let ty = (dy + row) as usize;
        if ty >= dst.height as usize {
            break;
        }
        let max_px = src.width.min(dst.width.saturating_sub(dx)) as usize;
        if max_px == 0 {
            continue;
        }
        let d_off = ty * dst_stride + dx as usize * 4;
        let s_off = row as usize * src_stride;
        let len = max_px * 4;
        dst.bgra[d_off..d_off + len].copy_from_slice(&src.bgra[s_off..s_off + len]);
    }
}

pub(crate) fn render_empty_hero_strip(
    dark_base: &ViewState,
    width_px: u32,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (h, scale) = (224u32, 1.0f32);
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let mut empty = r11_rich_state(dark_base, true, PaletteId::Blue, DashboardDensity::Bento);
    empty.accounts.clear();
    if let Some(m3) = empty.m3.as_mut() {
        let hero = &mut std::sync::Arc::make_mut(m3).dashboard.hero;
        hero.lowest_remaining_pct = None;
        hero.lowest_account_name.clear();
        hero.lowest_window_label.clear();
        hero.lowest_tone.clear();
        hero.nearest_reset_label.clear();
    }
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(width_px, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, width_px, h, hex_rgb(pal.surface));
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    push_text(
        &mut texts,
        "空账号 Hero 验收（无套餐时隐藏孤立 2dp 时间线 · HIG-44）",
        20.0,
        12.0,
        width_px as f32 - 40.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        pal.text_secondary,
    );
    let _ = render_bento_hero(
        &mut pm,
        &mut texts,
        &mut hits,
        &empty,
        true,
        PaletteId::Blue,
        20.0,
        36.0,
        width_px as f32 - 40.0,
        scale,
        pal,
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    extract_frame(&backing, true)
}

fn render_narrow_overview_panel(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (w, h, scale) = (336u32, 220u32, 1.0f32);
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(false, PaletteId::Blue);
    let soft = SoftMainTokens::resolve(false);
    let st = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    let ov = OverviewTabState::default();
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w, h, hex_rgb(pal.surface));
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    let _ = render_overview_tab_with_pulse(
        &mut pm,
        &mut texts,
        &mut hits,
        &st,
        &ov,
        renderer.icons,
        8.0,
        8.0,
        320.0,
        h as f32,
        0.0,
        scale,
        pal,
        0.0,
    );
    stroke_rounded_rect(
        &mut pm,
        0.5,
        0.5,
        w as f32 - 1.0,
        h as f32 - 1.0,
        8.0,
        1.0,
        rgba_color(soft.border),
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    extract_frame(&backing, true)
}

fn render_narrow_heatmap_panel(
    light_base: &ViewState,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (w, h, scale) = (332u32, 220u32, 1.0f32);
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(false, PaletteId::Blue);
    let soft = SoftMainTokens::resolve(false);
    let st = r11_rich_state(light_base, false, PaletteId::Blue, DashboardDensity::Bento);
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w, h, hex_rgb(pal.surface));
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    if let Some(m) = st.m3.as_ref() {
        let _ = render_bento_heatmap_with_currency(
            &mut pm,
            &mut texts,
            &mut hits,
            &m.dashboard,
            true,
            None,
            None,
            8.0,
            6.0,
            316.0,
            false,
            scale,
            pal,
            "¥",
            false,
            None,
        );
    }
    stroke_rounded_rect(
        &mut pm,
        0.5,
        0.5,
        w as f32 - 1.0,
        h as f32 - 1.0,
        8.0,
        1.0,
        rgba_color(soft.border),
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    extract_frame(&backing, true)
}

pub(crate) fn render_narrow_sort_and_heatmap_strip(
    light_base: &ViewState,
    width_px: u32,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let (h, scale) = (276u32, 1.0f32);
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(false, PaletteId::Blue);
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(width_px, h)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, width_px, h, hex_rgb(pal.surface));
    let mut texts = Vec::new();
    push_text(
        &mut texts,
        "窄屏 <340dp 总览头部（排序钮保持可见 · HIG-43）",
        24.0,
        16.0,
        420.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        pal.text_secondary,
    );
    push_text(
        &mut texts,
        "窄屏热力图（316dp / rw=107dp < 120dp 紧凑图例 · HIG-43）",
        476.0,
        16.0,
        460.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        pal.text_secondary,
    );
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    let mut strip = extract_frame(&backing, true)?;
    let left_panel = render_narrow_overview_panel(light_base, renderer)?;
    let right_panel = render_narrow_heatmap_panel(light_base, renderer)?;
    blit_frame(&mut strip, &left_panel, 24, 42);
    blit_frame(&mut strip, &right_panel, 476, 42);
    Ok(strip)
}

pub(crate) fn render_settings_button_states_strip(
    w_dp: f32,
    dpi_pct: u32,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let scale = (dpi_pct as f32 / 100.0).max(0.5);
    let w_px = (w_dp * scale).round().max(1.0) as u32;
    let h_dp = 88.0f32;
    let h_px = (h_dp * scale).round().max(1.0) as u32;
    let _g = PaletteFrameGuard::enter(PaletteId::Blue);
    let pal = resolve_palette_preset(true, PaletteId::Blue);
    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w_px, h_px)?;
    let mut pm = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut pm, w_px, h_px, hex_rgb(pal.surface));
    let (mut texts, mut hits) = (Vec::new(), Vec::new());
    push_text(
        &mut texts,
        "按钮语义态对照（150% DPI · 禁用态「刷新中…」/ 危险态「删除账号」· 无双焦点框）",
        24.0,
        14.0,
        w_dp - 48.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        pal.text_secondary,
    );
    {
        let mut rctx = RenderCtx::new(&mut pm, &mut texts, &mut hits, scale, pal);
        rctx.draw_disabled_button([24.0, 42.0, 112.0, 30.0], "刷新中…");
        rctx.draw_danger_button([152.0, 42.0, 112.0, 30.0], "删除账号", HitAction::None);
    }
    let _ = pm;
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    extract_frame(&backing, true)
}
