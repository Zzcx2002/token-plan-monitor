#![forbid(unsafe_code)]

//! Headless offscreen snapshot bridge for `main_window/*` (compiled ONLY with `--features ui-snapshot`).
//! Calls the real tab/settings/chrome/clip renderers directly and draws dashed-border
//! placeholders marking native Win32 `EDIT` child HWND bounds for visual inspection.

use std::time::Instant;

use tpm_core::presentation::{chrome_button_size, resolve_palette};

use crate::main_window::body_clip;
use crate::main_window::chrome;
use crate::main_window::controls::{
    draw_dashed_rounded_rect, draw_fluent_scrollbar, fit_dp, push_text, HitRegion, TextBufItem,
};
use crate::main_window::settings::{render_settings_tab, SettingsState};
use crate::main_window::tab_history::{render_history_tab, HistoryTabState};
use crate::main_window::tab_overview::{render_overview_tab, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab, TokensTabState};
use crate::render::canvas::{hex_color, ControlState};
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::{SharedRenderer, SurfaceBacking};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::edit_host::EditFieldSpec;

/// Parameters for rendering a single Main Window snapshot frame.
pub(crate) struct MainSnapshotParams<'a> {
    pub state: &'a ViewState,
    pub tab: MainTab,
    pub w_dp: f64,
    pub h_dp: f64,
    pub dpi_pct: u32,
    pub scroll_y: f32,
    pub overview: &'a OverviewTabState,
    pub tokens: &'a TokensTabState,
    pub history: &'a mut HistoryTabState,
    pub settings: &'a SettingsState,
}

/// Render a Main Window tab offscreen with real production renderers + dashed `EDIT` placeholders.
pub(crate) fn render_main_window_snapshot(
    params: MainSnapshotParams<'_>,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let scale = (f64::from(params.dpi_pct) / 100.0).max(0.5) as f32;
    let is_dark = params.state.effective_is_dark();
    let palette = resolve_palette(is_dark);
    let w_dp = params.w_dp.max(240.0) as f32;
    let h_dp = params.h_dp.max(200.0) as f32;
    let w_px = (w_dp * scale).round().max(1.0) as u32;
    let h_px = (h_dp * scale).round().max(1.0) as u32;

    let mut backing = SurfaceBacking::new();
    let (dib, pm) = backing.ensure(w_px, h_px)?;
    crate::main_window::render_sync::fill_main_l0_canvas(pm, w_px, h_px, scale, is_dark, palette);

    let nav_idx = MainTab::ALL
        .iter()
        .position(|t| *t == params.tab)
        .unwrap_or(0);
    let mut settled_anim = crate::main_window::anim::MainAnimState::new(true);
    settled_anim.set_nav_target(nav_idx, true);
    settled_anim.snap_all();
    let _anim_guard = crate::main_window::anim::AnimFrameGuard::enter(settled_anim);

    let mut hits: Vec<HitRegion> = Vec::with_capacity(64);
    let mut texts: Vec<TextBufItem> = Vec::with_capacity(128);
    let mut edits: Vec<EditFieldSpec> = Vec::with_capacity(16);
    let now = Instant::now();
    let mut pmut = pm.as_mut();

    let cm = chrome_button_size(params.w_dp);
    let body_y = cm.height_dp as f32 + 48.0;
    let pad_x = crate::render::layout_kit::Space::CONTENT_PAD_X_DP;
    let content_w = (w_dp - 2.0 * pad_x).max(180.0);
    let viewport_bottom = (h_dp - 8.0).max(body_y + 40.0);

    let content_h = match params.tab {
        MainTab::Overview => render_overview_tab(
            &mut pmut,
            &mut texts,
            &mut hits,
            params.state,
            params.overview,
            renderer.icons,
            pad_x,
            body_y,
            content_w,
            viewport_bottom,
            params.scroll_y,
            scale,
            palette,
        ),
        MainTab::Tokens => render_tokens_tab(
            &mut pmut,
            &mut texts,
            &mut hits,
            params.state,
            params.tokens,
            renderer.icons,
            pad_x,
            body_y,
            content_w,
            viewport_bottom,
            params.scroll_y,
            scale,
            palette,
            now,
        ),
        MainTab::History => render_history_tab(
            &mut pmut,
            &mut texts,
            &mut hits,
            params.state,
            params.history,
            renderer.icons,
            pad_x,
            body_y,
            content_w,
            viewport_bottom,
            params.scroll_y,
            scale,
            palette,
        ),
        MainTab::Settings => render_settings_tab(
            &mut pmut,
            &mut texts,
            &mut hits,
            &mut edits,
            params.state,
            params.settings,
            Some(renderer.icons),
            pad_x,
            body_y,
            content_w,
            params.scroll_y,
            (viewport_bottom - body_y).max(40.0),
            scale,
            palette,
        ),
    };

    let clip_top = if params.tab == MainTab::Settings {
        body_y + body_clip::SETTINGS_SUBTAB_BAR_H_DP
    } else {
        body_y
    };
    body_clip::clip_body_buffers(
        &mut pmut,
        &mut texts,
        &mut hits,
        w_dp,
        h_dp,
        clip_top,
        viewport_bottom,
        scale,
        palette,
    );

    if params.tab == MainTab::Settings {
        body_clip::draw_settings_subtab_bar(
            &mut pmut,
            &mut texts,
            &mut hits,
            params.settings.active_subtab,
            16.0,
            body_y,
            content_w,
            scale,
            palette,
        );
        draw_edit_placeholders(
            &mut pmut,
            &mut texts,
            &edits,
            params.settings,
            clip_top,
            viewport_bottom,
            scale,
            palette,
        );
    }

    let _ = chrome::draw_titlebar_and_nav(
        &mut pmut,
        &mut texts,
        &mut hits,
        params.w_dp,
        w_dp,
        scale,
        palette,
        is_dark,
        params.tab,
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
        false,
    );

    let vh = (h_dp - body_y - 8.0).max(40.0);
    draw_fluent_scrollbar(
        &mut pmut,
        &mut hits,
        w_dp - 10.0,
        body_y,
        vh,
        content_h,
        params.scroll_y,
        scale,
        false,
        false,
        palette,
    );

    let pm_w = pm.width();
    dib.copy_from_rgba_premul_strided(pm.data(), pm_w, w_px, h_px);
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);

    let stride = dib.stride_bytes();
    let row_bytes = (w_px as usize) * 4;
    let src = dib.pixels();
    let mut bgra = Vec::with_capacity(row_bytes * h_px as usize);
    for row in 0..h_px as usize {
        let off = row * stride;
        let end = off + row_bytes;
        if end > src.len() {
            return Err(format!("main snapshot DIB read out of bounds at row {row}"));
        }
        bgra.extend_from_slice(&src[off..end]);
    }
    Ok(RawSurfaceFrame {
        width: w_px,
        height: h_px,
        bgra,
        opaque: true,
    })
}

/// Overlay dashed-border placeholders showing exact native Win32 `EDIT` child HWND bounds.
#[allow(clippy::too_many_arguments)]
fn draw_edit_placeholders(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    edits: &[EditFieldSpec],
    settings: &SettingsState,
    body_y_dp: f32,
    viewport_bottom_dp: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    let min_y_px = body_y_dp * scale;
    let max_y_px = viewport_bottom_dp * scale;
    for spec in edits {
        if !spec.visible || spec.w_px <= 2 || spec.h_px <= 2 {
            continue;
        }
        let fx = spec.x_px as f32;
        let fy = spec.y_px as f32;
        let fw = spec.w_px as f32;
        let fh = spec.h_px as f32;
        if fy < min_y_px || fy + fh > max_y_px {
            continue;
        }
        let is_err = settings.field_error(spec.id).is_some();
        let border_hex = if is_err {
            palette.danger_text
        } else {
            palette.accent
        };
        draw_dashed_rounded_rect(
            pmut,
            fx,
            fy,
            fw,
            fh,
            3.0 * scale,
            1.0 * scale,
            [3.0 * scale, 2.5 * scale],
            hex_color(palette.field, 180),
            hex_color(border_hex, 210),
        );
        let (label, color_hex) = if !spec.value.is_empty() {
            if spec.password && !spec.revealed {
                ("••••••".to_string(), palette.text)
            } else {
                (spec.value.clone(), palette.text)
            }
        } else if !spec.placeholder.is_empty() {
            (spec.placeholder.clone(), palette.muted)
        } else {
            ("[EDIT]".to_string(), palette.muted)
        };
        let x_dp = fx / scale + 3.0;
        let y_dp = fy / scale + ((fh / scale - 14.0) * 0.5).max(0.0);
        let mw_dp = (fw / scale - 6.0).max(8.0);
        push_text(
            texts,
            fit_dp(&label, mw_dp, 11.0),
            x_dp,
            y_dp,
            mw_dp,
            14.0,
            TextRole::Body,
            11.0,
            color_hex,
        );
    }
}
