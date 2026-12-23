#![forbid(unsafe_code)]

//! Headless offscreen snapshot bridge for `surfaces/*` (compiled ONLY with `--features ui-snapshot`).
//! Calls the real production frame renderers directly into `SurfaceBacking` with zero shown HWNDs.

use std::collections::BTreeSet;

use tpm_core::presentation::{
    island_max_rows, resolve_palette, ISLAND_COLLAPSED_HEIGHT_DP, ISLAND_EXPANDED_MIN_WIDTH_DP,
};

use super::card_chrome::{card_chrome_layout, draw_card_header_chrome};
use super::card_render::draw_card_body;
use super::hover_preview::HoverPreviewSurface;
use super::island::ISLAND_OUTER_RADIUS_DP;
use super::island_render::{render_island_frame, visible_rows_with_groups};
use super::menu::FluentMenuSurface;
use super::menu_render::render_menu_frame;
use super::{dp_to_px, fill_active_rect, hex_rgb, SharedRenderer, SurfaceBacking, TextRow};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextDrawItem;
use crate::win32_sys::window::{Win32Window, WindowSpec};

/// Raw BGRA DIB frame captured from an offscreen `SurfaceBacking`.
pub(crate) struct RawSurfaceFrame {
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
    pub opaque: bool,
}

/// Pack the active `(w, h)` rectangle out of `backing`'s strided BGRA DIB buffer.
pub(super) fn extract_frame(
    backing: &SurfaceBacking,
    opaque: bool,
) -> Result<RawSurfaceFrame, String> {
    let Some((dib, _)) = backing.buf.as_ref() else {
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
        height: ISLAND_COLLAPSED_HEIGHT_DP,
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
    let pal = resolve_palette(is_dark);
    let s = scale as f32;
    let w = dp_to_px(w_dp, scale) as u32;
    let h = dp_to_px(h_dp, scale) as u32;

    let mut backing = SurfaceBacking::new();
    let (dib, pm) = backing.ensure(w, h)?;
    fill_active_rect(pm, w, h, hex_rgb(pal.surface));
    let mut view = pm.as_mut();
    let mut text_items: Vec<TextRow> = Vec::new();
    let g = card_chrome_layout(w_dp, h_dp, scale);
    let _has_pager = draw_card_header_chrome(
        &mut view,
        &mut text_items,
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
    draw_card_body(
        &mut view,
        &mut text_items,
        &mut row_hits,
        state,
        renderer,
        pal,
        is_dark,
        w_dp,
        h_dp,
        s,
    );

    dib.copy_from_rgba_premul_strided(pm.data(), pm.width(), w, h);
    let draw_list: Vec<TextDrawItem<'_>> = text_items
        .iter()
        .map(|(t, x, y, mw, role, fp, rgb)| TextDrawItem {
            text: t,
            x: *x,
            y: *y,
            max_w: *mw,
            max_h: 26.0,
            role: *role,
            font_px: *fp,
            rgb: *rgb,
        })
        .collect();
    if let Some(dw) = renderer.dwrite.as_ref() {
        let _ = dw.draw_text_cleartype_batch_dpi(dib, &draw_list, s);
    } else {
        for (text, x, y, _, _, fp, rgb) in &text_items {
            dib.draw_gdi_fallback_text(
                text,
                (*x * s) as i32,
                (*y * s) as i32,
                (*fp * s).round() as i32,
                *rgb,
                false,
            );
        }
    }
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
    let scale = (f64::from(dpi_pct) / 100.0).max(0.5);
    let is_dark = state.effective_is_dark();
    let work_h_dp = 960.0;
    let collapsed = BTreeSet::new();
    let (w_dp, h_dp) = if !expanded {
        (248.0, ISLAND_COLLAPSED_HEIGHT_DP as f64)
    } else {
        let visible_rows = visible_rows_with_groups(&state.agents, &collapsed);
        let max_rows = island_max_rows(work_h_dp);
        let shown = visible_rows.len().min(max_rows);
        let models_h = if state
            .m3
            .as_ref()
            .is_some_and(|m| !m.metered_models.is_empty() || state.metered.live_tok_s > 0.0)
        {
            16.0
        } else {
            0.0
        };
        let overflow_h = if state.agent_overflow > 0 || visible_rows.len() > max_rows {
            22.0
        } else {
            4.0
        };
        let h_dp = 32.0 + shown as f64 * 26.0 + models_h + overflow_h + 6.0;
        (ISLAND_EXPANDED_MIN_WIDTH_DP as f64, h_dp.max(92.0))
    };

    let win = create_hidden_layered_window("TPM Snapshot Island", is_dark)?;
    let _ = ISLAND_OUTER_RADIUS_DP;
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
        0,
        1.0,
        work_h_dp,
        18,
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
    let frame = hover.snapshot_render_hover(state, scale, renderer)?;
    let w_dp = f64::from(frame.width) / scale;
    let h_dp = f64::from(frame.height) / scale;
    Ok((w_dp, h_dp, frame))
}
