#![forbid(unsafe_code)]

//! Headless offscreen snapshot bridge for `main_window/*` (compiled ONLY with `--features ui-snapshot`).
//! Calls the real tab/settings/chrome/clip renderers directly and draws dashed-border
//! placeholders marking native Win32 `EDIT` child HWND bounds for visual inspection.

use std::time::Instant;

use crate::main_window::body_clip;
use crate::main_window::chrome;
use crate::main_window::controls::{
    draw_dashed_rounded_rect, draw_fluent_scrollbar, fit_dp, push_text, HitAction, HitRegion,
    TextBufItem,
};
use crate::main_window::settings::{render_hookup_page, render_settings_tab, SettingsState};
use crate::main_window::sidebar;
use crate::main_window::sidebar_anim::SidebarState;
use crate::main_window::tab_history::{render_history_tab, HistoryTabState};
use crate::main_window::tab_overview::{render_overview_tab, OverviewTabState};
use crate::main_window::tab_tokens::{render_tokens_tab, TokensTabState};
use crate::render::canvas::{hex_color, ControlState};
use crate::state::ViewState;
use crate::state_m3::MainTab;
use crate::surfaces::snapshot_hooks::RawSurfaceFrame;
use crate::surfaces::{dib_pixmap_mut, SharedRenderer, SurfaceBacking};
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

/// Optional settled Wave R9/R10 sidebar & overlay state overrides for snapshot scenes.
#[derive(Clone, Debug)]
pub(crate) struct SidebarSnapshotOpts {
    pub user_collapsed: bool,
    pub rail_tooltip_item: Option<u8>,
    pub focus_slot: Option<u8>,
    pub focus_content_idx: Option<usize>,
    pub hover_tooltip: Option<(Vec<String>, f32, f32)>,
    pub hover_heatmap_tooltip: Option<Vec<String>>,
    pub hover_action: Option<HitAction>,
    pub hover_tooltip_match: Option<String>,
    pub focused_edit_id: Option<u16>,
    pub show_edit_placeholders: bool,
}

impl Default for SidebarSnapshotOpts {
    fn default() -> Self {
        Self {
            user_collapsed: false,
            rail_tooltip_item: None,
            focus_slot: None,
            focus_content_idx: None,
            hover_tooltip: None,
            hover_heatmap_tooltip: None,
            hover_action: None,
            hover_tooltip_match: None,
            focused_edit_id: None,
            show_edit_placeholders: true,
        }
    }
}

/// Render a Main Window tab offscreen with real production renderers + dashed `EDIT` placeholders.
pub(crate) fn render_main_window_snapshot(
    params: MainSnapshotParams<'_>,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    render_main_window_snapshot_with_opts(params, SidebarSnapshotOpts::default(), renderer)
}

/// Render a Main Window tab offscreen with settled Wave R9 sidebar state overrides.
pub(crate) fn render_main_window_snapshot_with_opts(
    params: MainSnapshotParams<'_>,
    opts: SidebarSnapshotOpts,
    renderer: &SharedRenderer,
) -> Result<RawSurfaceFrame, String> {
    let scale = (f64::from(params.dpi_pct) / 100.0).max(0.5) as f32;
    let is_dark = params.state.effective_is_dark();
    let palette_id = crate::render::palette_presets::palette_id_for_state(params.state);
    let palette = crate::render::palette_presets::resolve_palette_preset(is_dark, palette_id);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(palette_id);
    let w_dp = params.w_dp.max(240.0) as f32;
    let h_dp = params.h_dp.max(200.0) as f32;
    let w_px = (w_dp * scale).round().max(1.0) as u32;
    let h_px = (h_dp * scale).round().max(1.0) as u32;

    let mut backing = SurfaceBacking::new();
    let dib = backing.ensure_dib(w_px, h_px)?;
    let mut pmut = dib_pixmap_mut(dib)?;
    crate::main_window::render_sync::fill_main_l0_canvas(
        &mut pmut, w_px, h_px, scale, is_dark, palette,
    );

    let nav_idx = MainTab::ALL
        .iter()
        .position(|t| *t == params.tab)
        .unwrap_or(0);
    let mut settled_anim = crate::main_window::anim::MainAnimState::new(true);
    settled_anim.set_nav_target(nav_idx, true);
    settled_anim.snap_all();
    if let Some(ref act) = opts.hover_action {
        let key = crate::main_window::anim_keys::hit_action_key(act);
        if key != 0 {
            settled_anim.set_hover(key, true);
        }
    }
    let _anim_guard = crate::main_window::anim::AnimFrameGuard::enter(settled_anim);

    let mut hits: Vec<HitRegion> = Vec::with_capacity(64);
    let mut texts: Vec<TextBufItem> = Vec::with_capacity(128);
    let mut edits: Vec<EditFieldSpec> = Vec::with_capacity(16);
    let now = Instant::now();

    let mut sb = SidebarState::new(opts.user_collapsed, w_dp);
    if let Some(tip_idx) = opts.rail_tooltip_item {
        sb.on_rail_hover_enter(tip_idx, false, true);
    }
    let shell =
        sidebar::ShellLayout::compute(w_dp, h_dp, sb.width_dp(), sb.target_width_dp(), params.tab);
    let (body_y, clip_top, viewport_bottom) = (shell.body_y, shell.clip_top, shell.viewport_bottom);
    let (pad_x, content_w) = (shell.content_x, shell.content_w);
    let _edit_x_guard = body_clip::EditClipXGuard::enter(shell.sidebar_w, w_dp, false);
    let _phase_snap_guard = crate::render::agent_phase_anim::PhaseSlotFrameGuard::enter(true, true);
    let (content_h, mut overlay_queue) = {
        let og =
            crate::main_window::overlay::OverlayFrameGuard::enter(clip_top, viewport_bottom, w_dp);
        let h = match params.tab {
            MainTab::Overview => {
                8.0 + render_overview_tab(
                    &mut pmut,
                    &mut texts,
                    &mut hits,
                    params.state,
                    params.overview,
                    renderer.icons,
                    pad_x,
                    body_y + 8.0,
                    content_w,
                    viewport_bottom,
                    params.scroll_y,
                    scale,
                    palette,
                )
            }
            MainTab::Tokens => {
                8.0 + render_tokens_tab(
                    &mut pmut,
                    &mut texts,
                    &mut hits,
                    params.state,
                    params.tokens,
                    renderer.icons,
                    pad_x,
                    body_y + 8.0,
                    content_w,
                    viewport_bottom,
                    params.scroll_y,
                    scale,
                    palette,
                    now,
                )
            }
            MainTab::History => {
                8.0 + render_history_tab(
                    &mut pmut,
                    &mut texts,
                    &mut hits,
                    params.state,
                    params.history,
                    renderer.icons,
                    pad_x,
                    body_y + 8.0,
                    content_w,
                    viewport_bottom,
                    params.scroll_y,
                    scale,
                    palette,
                )
            }
            MainTab::Hookup => {
                8.0 + render_hookup_page(
                    &mut pmut,
                    &mut texts,
                    &mut hits,
                    &mut edits,
                    params.settings,
                    Some(renderer.icons),
                    is_dark,
                    pad_x,
                    body_y + 8.0 - params.scroll_y,
                    content_w,
                    clip_top,
                    viewport_bottom,
                    scale,
                    palette,
                )
            }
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
        (h, og.take_queue())
    };
    overlay_queue.rail_tooltip = crate::main_window::overlay::layout_rail_tooltip(&shell, &sb);
    let mut overlay_layout =
        crate::main_window::overlay::layout_overlays(&overlay_queue, &shell, scale, 0.0);
    if let Some(ref hm_lines) = opts.hover_heatmap_tooltip {
        if let (Some((gx, gy)), Some(hm_idx)) = (
            params.tokens.heatmap_grid_origin.get(),
            params.tokens.hover_heatmap_idx,
        ) {
            let (ax, ay) = crate::main_window::bento_heatmap::heatmap_tooltip_anchor_for_cell(
                gx,
                gy - 14.0,
                hm_idx,
                hm_lines,
            );
            let _ = overlay_layout.push_hover_tooltip(hm_lines, ax, ay, w_dp, h_dp, scale);
        }
    } else if let Some((ref lines, hx, hy)) = opts.hover_tooltip {
        let _ = overlay_layout.push_hover_tooltip(lines, hx, hy, w_dp, h_dp, scale);
    } else if let Some(ref needle) = opts.hover_tooltip_match {
        if let Some(hit) = hits.iter().rev().find(|h| {
            h.tooltip
                .as_ref()
                .is_some_and(|ls| ls.iter().any(|l| l == needle))
        }) {
            let lines = hit.tooltip.as_deref().unwrap_or(&[]);
            let ax = hit.x + hit.w * 0.5;
            let ay = hit.y + hit.h * 0.5;
            let _ = overlay_layout.push_hover_tooltip(lines, ax, ay, w_dp, h_dp, scale);
        }
    }
    let is_settings = params.tab == MainTab::Settings;
    let is_edit_tab = matches!(params.tab, MainTab::Settings | MainTab::Hookup);
    if is_edit_tab && !overlay_layout.overlay_rects_px.is_empty() {
        let _ = chrome::apply_overlay_edit_occlusion(
            &mut texts,
            &mut edits,
            &overlay_layout.overlay_rects_px,
            None,
            shell.sidebar_w,
            w_dp,
            clip_top,
            viewport_bottom,
            scale,
            palette,
        );
    }
    body_clip::finalize_body_clip(
        &mut pmut,
        &mut texts,
        &mut hits,
        is_settings,
        params.settings.active_subtab,
        shell.sidebar_w,
        pad_x,
        w_dp,
        h_dp,
        body_y,
        content_w,
        viewport_bottom,
        scale,
        palette,
    );
    if is_edit_tab {
        draw_edit_placeholders_with_border(
            &mut pmut,
            &mut texts,
            &edits,
            params.settings,
            shell.sidebar_w,
            clip_top,
            viewport_bottom,
            scale,
            palette,
            opts.show_edit_placeholders,
        );
        if let Some(fid) = opts.focused_edit_id {
            crate::main_window::sidebar_layout::draw_focused_edit_outline(
                &mut pmut,
                &edits,
                Some(fid),
                scale,
                palette,
            );
        }
    }
    chrome::draw_right_caption(
        &mut pmut,
        &mut texts,
        &mut hits,
        &shell,
        scale,
        palette,
        params.tab,
        params.settings.active_subtab,
        ControlState::Normal,
        ControlState::Normal,
        ControlState::Normal,
        false,
    );
    sidebar::draw_sidebar(
        &mut pmut,
        &mut texts,
        &mut hits,
        &shell,
        params.state,
        &sb,
        params.tab,
        is_dark,
        opts.focus_slot,
        scale,
        palette,
    );
    let vh = shell.viewport_h();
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
    if let Some(idx) = opts.focus_content_idx {
        let focusable = crate::main_window::input::content_focusable_hit_indices(&hits);
        if let Some(&hit_i) = focusable.get(idx) {
            let hr = &hits[hit_i];
            let is_hc = crate::render::palette_presets::active_frame_palette()
                == crate::state_dashboard::PaletteId::Hc;
            crate::main_window::render_sync::draw_content_focus_ring(
                &mut pmut,
                [hr.x, hr.y, hr.w, hr.h],
                body_y,
                viewport_bottom,
                scale,
                is_dark,
                is_hc,
            );
        }
    }
    let _ = (pmut,);
    dib.swizzle_rgba_to_bgra_in_place();
    chrome::draw_main_texts(dib, &texts, renderer.dwrite.as_ref(), scale);
    let mut overlay_texts: Vec<TextBufItem> = Vec::with_capacity(32);
    crate::main_window::overlay::render_overlays_pass2(
        dib,
        &overlay_layout,
        &mut overlay_texts,
        &mut hits,
        renderer.icons,
        renderer.dwrite.as_ref(),
        None,
        h_dp,
        scale,
        palette,
    )?;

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
pub(crate) fn draw_edit_placeholders(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    edits: &[EditFieldSpec],
    settings: &SettingsState,
    sidebar_w_dp: f32,
    body_y_dp: f32,
    viewport_bottom_dp: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
) {
    draw_edit_placeholders_with_border(
        pmut,
        texts,
        edits,
        settings,
        sidebar_w_dp,
        body_y_dp,
        viewport_bottom_dp,
        scale,
        palette,
        true,
    );
}

#[allow(clippy::too_many_arguments)]
fn draw_edit_placeholders_with_border(
    pmut: &mut tiny_skia::PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    edits: &[EditFieldSpec],
    settings: &SettingsState,
    sidebar_w_dp: f32,
    body_y_dp: f32,
    viewport_bottom_dp: f32,
    scale: f32,
    palette: &tpm_core::presentation::SemanticPalette,
    draw_dashed_border: bool,
) {
    let min_x_px = sidebar_w_dp * scale;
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
        if fx < min_x_px || fy < min_y_px || fy + fh > max_y_px {
            continue;
        }
        if draw_dashed_border {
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
        }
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
        let x_dp = fx / scale + 6.0;
        let y_dp = fy / scale + ((fh / scale - 14.0) * 0.5).max(0.0);
        let mw_dp = (fw / scale - 12.0).max(8.0);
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
