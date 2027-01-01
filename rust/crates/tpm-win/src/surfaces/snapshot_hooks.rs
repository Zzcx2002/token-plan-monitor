#![forbid(unsafe_code)]

//! Headless offscreen snapshot bridge for `surfaces/*` (compiled ONLY with `--features ui-snapshot`).
//! Calls the real production frame renderers directly into `SurfaceBacking` with zero shown HWNDs.

use std::collections::BTreeSet;

use tpm_core::presentation::resolve_palette;

use super::card_chrome::{card_chrome_layout, draw_card_header_chrome_centered};
use super::card_render::draw_card_body_centered;
use super::hover_preview::HoverPreviewSurface;
use super::island_geom::{island_target_size_dp, ISLAND_COLLAPSED_H_V2_DP};
use super::island_render::render_island_frame;
use super::menu::FluentMenuSurface;
use super::menu_render::render_menu_frame;
use super::{
    dib_pixmap_mut, dp_to_px, fill_active_rect, flush_text_rows, hex_rgb, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::state::ViewState;
use crate::win32_sys::window::{Win32Window, WindowSpec};

/// Raw BGRA DIB frame captured from an offscreen `SurfaceBacking`.
pub(crate) struct RawSurfaceFrame {
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
    pub opaque: bool,
}

/// Pack the active `(w, h)` rectangle out of `backing`'s strided BGRA DIB buffer.
pub(crate) fn extract_frame(
    backing: &SurfaceBacking,
    opaque: bool,
) -> Result<RawSurfaceFrame, String> {
    let Some(dib) = backing.active_dib() else {
        return Err("snapshot backing buffer was not allocated".to_string());
    };
    let w = backing.active_w.min(dib.width());
    let h = backing.active_h.min(dib.height());
    if w == 0 || h == 0 {
        return Err("snapshot backing dimensions are zero".to_string());
    }
    let stride = dib.stride_bytes();
    let row_bytes = (w as usize) * 4;
    let src = dib.pixels();
    let mut bgra = Vec::with_capacity(row_bytes * h as usize);
    for row in 0..h as usize {
        let off = row * stride;
        let end = off + row_bytes;
        if end > src.len() {
            return Err(format!("snapshot DIB read out of bounds at row {row}"));
        }
        bgra.extend_from_slice(&src[off..end]);
    }
    Ok(RawSurfaceFrame {
        width: w,
        height: h,
        bgra,
        opaque,
    })
}

fn create_hidden_layered_window(title: &str, is_dark: bool) -> Result<Win32Window, String> {
    let pal = resolve_palette(is_dark);
    Win32Window::create(&WindowSpec {
        title,
        x: -20_000,
        y: -20_000,
        width: 240,
        height: ISLAND_COLLAPSED_H_V2_DP as i32,
        layered: true,
        tool_window: true,
        resizable: false,
        is_dark,
        surface_rgb: hex_rgb(pal.island_surface),
        border_rgb: hex_rgb(pal.island_border),
        small_round: false,
    })
}

/// Render `DesktopCard` offscreen via the real `card_chrome` + `card_render` pipeline.
pub(crate) fn render_card_snapshot(
    state: &ViewState,
    renderer: &SharedRenderer,
    w_dp: f64,
    h_dp: f64,
    dpi_pct: u32,
) -> Result<RawSurfaceFrame, String> {
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let is_dark = state.effective_is_dark();
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
    let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
    let s = scale as f32;
    let w = dp_to_px(w_dp, scale) as u32;
    let h = dp_to_px(h_dp, scale) as u32;

    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w, h)?;
    let mut view = dib_pixmap_mut(dib)?;
    fill_active_rect(&mut view, w, h, hex_rgb(pal.surface));
    let mut text_items: Vec<TextRow> = Vec::new();
    let mut centered_mask = 0u64;
    let g = card_chrome_layout(w_dp, h_dp, scale);
    let _has_pager = draw_card_header_chrome_centered(
        &mut view,
        &mut text_items,
        &mut centered_mask,
        &g,
        state,
        pal,
        is_dark,
        w,
        s,
        false,
        false,
        0,
        false,
    );
    let mut row_hits = Vec::new();
    let _card_snap_guard = super::card_chips::CardPhaseFrameGuard::enter(true, true);
    draw_card_body_centered(
        &mut view,
        &mut text_items,
        &mut centered_mask,
        &mut row_hits,
        state,
        renderer,
        pal,
        is_dark,
        w_dp,
        h_dp,
        s,
    );

    let _ = (view,);
    dib.swizzle_rgba_to_bgra_in_place();
    flush_text_rows(dib, renderer.dwrite.as_ref(), &text_items, centered_mask, s);
    extract_frame(&backing, true)
}

/// Render `DynamicIsland` offscreen via the real `island_render::render_island_frame`.
pub(crate) fn render_island_snapshot(
    state: &ViewState,
    renderer: &SharedRenderer,
    expanded: bool,
    pinned: bool,
    snapped: bool,
    dpi_pct: u32,
) -> Result<(f64, f64, RawSurfaceFrame), String> {
    render_island_snapshot_delta(state, renderer, expanded, pinned, snapped, dpi_pct, 0)
}

/// Render `DynamicIsland` offscreen with an explicit `+Δ` token pulse badge count.
pub(crate) fn render_island_snapshot_delta(
    state: &ViewState,
    renderer: &SharedRenderer,
    expanded: bool,
    pinned: bool,
    snapped: bool,
    dpi_pct: u32,
    delta_tokens: u64,
) -> Result<(f64, f64, RawSurfaceFrame), String> {
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let is_dark = true; // All-day Obsidian L2 (`D-31`, `LOW-1` fix).
    let work_h_dp = 960.0;
    let collapsed = BTreeSet::new();
    let (w_dp, h_dp) = island_target_size_dp(expanded, &collapsed, delta_tokens, state, work_h_dp);

    let win = create_hidden_layered_window("TPM Snapshot Island", is_dark)?;
    let mut backing = SurfaceBacking::new();
    let mut row_hits = Vec::new();
    let mut pin_hit = (0.0, 0.0, 0.0, 0.0);
    let mut footer_hit = None;
    let pulse_running = state.has_pulsing_agent();
    let pulse_phase = if pulse_running { 0.35 } else { 0.0 };
    let _ = render_island_frame(
        &win,
        &mut backing,
        (-20_000, -20_000),
        scale,
        expanded,
        pinned,
        if snapped { 1.0 } else { 0.0 },
        pulse_phase,
        pulse_running,
        delta_tokens,
        1.0,
        work_h_dp,
        0,
        &collapsed,
        &mut row_hits,
        &mut pin_hit,
        &mut footer_hit,
        w_dp,
        h_dp,
        state,
        renderer,
    );
    let frame = extract_frame(&backing, false)?;
    Ok((w_dp, h_dp, frame))
}

/// Render `FluentMenuSurface` offscreen via the real `menu_render::render_menu_frame`.
pub(crate) fn render_menu_snapshot(
    state: &ViewState,
    renderer: &SharedRenderer,
    card_visible: bool,
    island_visible: bool,
    selected_idx: Option<usize>,
    dpi_pct: u32,
) -> Result<(f64, f64, RawSurfaceFrame), String> {
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let is_dark = state.effective_is_dark();
    let mut menu = FluentMenuSurface::new(is_dark)?;
    let (w_dp, h_dp, items) = menu.snapshot_entries(state, card_visible, island_visible);
    let dpi_w = dp_to_px(w_dp, scale);
    let dpi_h = dp_to_px(h_dp, scale);
    let win = create_hidden_layered_window("TPM Snapshot Menu", is_dark)?;
    let mut backing = SurfaceBacking::new();
    let _ = render_menu_frame(
        &win,
        &mut backing,
        (-20_000, -20_000),
        scale,
        dpi_w,
        dpi_h,
        &items,
        selected_idx,
        state,
        renderer,
    );
    let frame = extract_frame(&backing, false)?;
    Ok((w_dp, h_dp, frame))
}

/// Render `HoverPreviewSurface` offscreen via the real `HoverPreviewSurface::render`.
pub(crate) fn render_hover_snapshot(
    state: &ViewState,
    renderer: &SharedRenderer,
    dpi_pct: u32,
) -> Result<(f64, f64, RawSurfaceFrame), String> {
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let is_dark = state.effective_is_dark();
    let mut hover = HoverPreviewSurface::new(is_dark)?;
    let (w_dp, h_dp) = hover.content_size_dp(state);
    let frame = hover.snapshot_render_hover(state, scale, renderer)?;
    Ok((w_dp, h_dp, frame))
}

/// Render `IslandMenuSurface` offscreen via the real backing renderer (zero HWND).
pub(crate) fn render_island_menu_snapshot(
    state: &ViewState,
    renderer: &SharedRenderer,
    pinned: bool,
    expanded: bool,
    hover_idx: Option<usize>,
    dpi_pct: u32,
) -> Result<(f64, f64, RawSurfaceFrame), String> {
    use super::island_menu::{menu_height_dp, IslandMenuAction, MENU_W_DP};
    use super::surface_chrome::render_island_menu_backing;
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let items = vec![
        (
            IslandMenuAction::TogglePin,
            if pinned {
                "取消固定"
            } else {
                "固定展开"
            }
            .to_string(),
            pinned,
        ),
        (
            IslandMenuAction::ToggleExpand,
            if expanded {
                "收起悬浮胶囊"
            } else {
                "展开悬浮胶囊"
            }
            .to_string(),
            false,
        ),
        (
            IslandMenuAction::DockTopCenter,
            "吸附到顶部中央".to_string(),
            false,
        ),
        (
            IslandMenuAction::ToggleShowIdle,
            "空闲时常显".to_string(),
            state.agent_island_show_idle,
        ),
        (IslandMenuAction::Hide, "隐藏悬浮胶囊".to_string(), false),
    ];
    let h_dp = menu_height_dp(items.len());
    let mut backing = SurfaceBacking::new();
    let _ = render_island_menu_backing(
        &mut backing,
        &items,
        hover_idx,
        None,
        scale,
        state,
        renderer,
    )?;
    let frame = extract_frame(&backing, false)?;
    Ok((MENU_W_DP, h_dp, frame))
}
