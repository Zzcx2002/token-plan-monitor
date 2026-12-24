#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (Dynamic Island 2.0, `<= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::{mix_rgb, resolve_palette, SemanticPalette};

use super::island_geom::{
    delta_badge_width_dp, draw_island_brand_icon, is_idle_compact, island_clean_title,
    island_corner_radius_dp, status_pill_label,
};
use super::island_render_expanded::render_island_expanded;
use super::layered_shadow::{
    draw_layered_shadow, island_shadow_spec, pad_px as shadow_pad_px, window_pos_from_content,
    ISLAND_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_phase_icon, draw_ring_halo, draw_snap_indicator, draw_wave_bars};
use crate::render::layout_kit::phase_visual;
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;

pub(super) fn format_elapsed(row: &AgentRowView, tick_delta_secs: u64) -> String {
    if let Some(base) = row.elapsed_base_secs {
        let total = base.saturating_add(tick_delta_secs);
        if total >= 3600 {
            format!("{}h{:02}m", total / 3600, (total % 3600) / 60)
        } else if total >= 60 {
            format!("{}m{:02}s", total / 60, total % 60)
        } else {
            format!("{total}s")
        }
    } else {
        row.elapsed_label.clone()
    }
}

pub(super) fn visible_rows_with_groups<'a>(
    agents: &'a [AgentRowView],
    collapsed: &BTreeSet<String>,
) -> Vec<(&'a AgentRowView, Option<String>)> {
    let mut out = Vec::with_capacity(agents.len());
    let mut cur_parent: Option<String> = None;
    for row in agents {
        if !row.is_subagent {
            cur_parent = Some(row.title.clone());
            out.push((row, cur_parent.clone()));
        } else {
            let skip = cur_parent.as_deref().is_some_and(|p| collapsed.contains(p));
            if !skip {
                out.push((row, cur_parent.clone()));
            }
        }
    }
    out
}

pub(super) fn tone_colors(tone: &str, pal: &SemanticPalette) -> (&'static str, &'static str) {
    match tone {
        "warning" => (pal.status_warning_tint, pal.status_warning_text),
        "info" => (pal.status_info_tint, pal.status_info_text),
        "subagent" => (pal.subagent_surface, pal.subagent),
        "ok" => (pal.status_ok_tint, pal.status_ok_text),
        "waiting" => (pal.status_waiting_tint, pal.status_waiting_text),
        _ => (pal.status_muted_tint, pal.status_muted_text),
    }
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_delta_badge(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    delta_tokens: u64,
    delta_alpha: f32,
    right_x_dp: f32,
    center_y_dp: f32,
    pad_f: f32,
    s: f32,
    pal: &SemanticPalette,
) -> f32 {
    if delta_tokens == 0 {
        return 0.0;
    }
    let dtxt = format!("+{}", format_tokens_compact(delta_tokens));
    let dw = delta_badge_width_dp(delta_tokens);
    let dx = right_x_dp - dw;
    let ph = 18.0_f32;
    let py = center_y_dp - ph * 0.5;
    let bg_a = (delta_alpha.clamp(0.15, 1.0) * 60.0).round() as u8;
    fill_rounded_rect(
        view,
        pad_f + dx * s,
        pad_f + py * s,
        dw * s,
        ph * s,
        (ph * 0.5) * s,
        hex_rgba(pal.accent, bg_a),
    );
    text_items.push((
        dtxt,
        dx + 6.0,
        py + 2.0,
        (dw - 10.0).max(16.0),
        TextRole::NumericBold,
        10.0,
        hex_rgb(pal.accent),
    ));
    dw
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_phase_indicator(
    view: &mut PixmapMut<'_>,
    phase: AgentPhase,
    pulse_running: bool,
    pulse_phase: f32,
    cx_dp: f32,
    cy_dp: f32,
    icon_sz_dp: f32,
    pad_f: f32,
    s: f32,
    bg_col: Color,
    pal: &SemanticPalette,
) {
    let pv = phase_visual(phase, pal);
    let col = hex_rgba(pv.color_hex, 255);
    if phase == AgentPhase::Running && pulse_running {
        let wave_h = if icon_sz_dp >= 10.0 { 4.0 } else { 3.0 };
        let bars = [
            (wave_h + wave_h * (pulse_phase * std::f32::consts::TAU).sin().abs()) * s,
            (wave_h
                + 1.0
                + (wave_h + 1.0) * ((pulse_phase + 0.33) * std::f32::consts::TAU).sin().abs())
                * s,
            (wave_h + wave_h * ((pulse_phase + 0.66) * std::f32::consts::TAU).sin().abs()) * s,
        ];
        draw_wave_bars(
            view,
            pad_f + (cx_dp - 4.5) * s,
            pad_f + cy_dp * s,
            &bars,
            col,
        );
    } else {
        if phase.is_pulsing() && pulse_running {
            draw_ring_halo(
                view,
                pad_f + cx_dp * s,
                pad_f + cy_dp * s,
                (icon_sz_dp * 0.58) * s,
                pulse_phase,
                col,
            );
        }
        draw_phase_icon(
            view,
            pad_f + cx_dp * s,
            pad_f + cy_dp * s,
            icon_sz_dp * s,
            pv.icon,
            col,
            bg_col,
        );
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_island_frame(
    win: &Win32Window,
    backing: &mut SurfaceBacking,
    pos: (i32, i32),
    scale: f64,
    expanded: bool,
    pinned: bool,
    snap_alpha: f32,
    pulse_phase: f32,
    pulse_running: bool,
    delta_tokens: u64,
    delta_alpha: f32,
    work_h_dp: f64,
    tick_delta_secs: u64,
    collapsed: &BTreeSet<String>,
    row_hits: &mut Vec<(f64, f64, String)>,
    pin_hit: &mut (f64, f64, f64, f64),
    footer_hit: &mut Option<(f64, f64)>,
    w_dp: f64,
    h_dp: f64,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    let is_dark = state.effective_is_dark();
    let pal = resolve_palette(is_dark);
    let s = scale as f32;
    let cw = dp_to_px(w_dp, scale) as u32;
    let ch = dp_to_px(h_dp, scale) as u32;
    let pad = shadow_pad_px(ISLAND_SHADOW_PAD_DP, scale);
    let pad_f = pad as f32;
    let pad_dp = pad_f / s;
    let w = cw + (pad as u32) * 2;
    let h = ch + (pad as u32) * 2;
    backing.with_scratch(renderer, w, h, |dib, pm| {
        clear_active_rect(pm, w, h);

        let mut view: PixmapMut<'_> = pm.as_mut();
        let radius = island_corner_radius_dp(expanded, h_dp as f32) * s;
        let stroke_radius = (radius - 0.5).max(0.0);
        draw_layered_shadow(
            &mut view,
            cw,
            ch,
            pad,
            radius,
            s,
            island_shadow_spec(is_dark),
        );
        let sa = snap_alpha.clamp(0.0, 1.0);
        let border_rgb = mix_rgb(hex_rgb(pal.island_border), hex_rgb(pal.accent), sa);
        let bg_col = hex_rgba(pal.island_surface, 255);
        fill_rounded_rect(
            &mut view, pad_f, pad_f, cw as f32, ch as f32, radius, bg_col,
        );
        stroke_rounded_rect(
            &mut view,
            pad_f + 0.5,
            pad_f + 0.5,
            cw as f32 - 1.0,
            ch as f32 - 1.0,
            stroke_radius,
            1.0,
            Color::from_rgba8(border_rgb.0, border_rgb.1, border_rgb.2, 255),
        );
        if sa > 0.01 {
            draw_snap_indicator(
                &mut view,
                pad_f + cw as f32 * 0.5,
                pad_f + 4.0 * s,
                s,
                hex_rgba(pal.accent, (220.0 * sa).round() as u8),
            );
        }

        let mut text_items: Vec<TextRow> = Vec::new();
        let (text_rgb, muted_rgb) = (hex_rgb(pal.text), hex_rgb(pal.muted));
        let wf = w_dp as f32;
        let hf = h_dp as f32;
        let mid_y = hf * 0.5;
        row_hits.clear();
        *footer_hit = None;

        if !expanded {
            if is_idle_compact(state, delta_tokens) {
                draw_phase_indicator(
                    &mut view,
                    AgentPhase::Idle,
                    false,
                    0.0,
                    18.0,
                    mid_y,
                    8.0,
                    pad_f,
                    s,
                    bg_col,
                    pal,
                );
                text_items.push((
                    "等待中".to_string(),
                    30.0,
                    mid_y - 7.5,
                    (wf - 44.0).max(24.0),
                    TextRole::Body,
                    11.0,
                    muted_rgb,
                ));
            } else {
                let lead = state.agents.first();
                let phase = lead.map_or(AgentPhase::Idle, |a| a.phase);
                // Left slot: arc-safe padding >= 17dp before icons.
                draw_phase_indicator(
                    &mut view,
                    phase,
                    pulse_running,
                    pulse_phase,
                    20.0,
                    mid_y,
                    9.5,
                    pad_f,
                    s,
                    bg_col,
                    pal,
                );
                if let Some(a) = lead {
                    draw_island_brand_icon(
                        &mut view,
                        renderer.icons,
                        &a.brand_id,
                        30.0,
                        mid_y - 8.0,
                        16.0,
                        s,
                        is_dark,
                    );
                }
                // Right slot: reserve non-truncating +Delta, Orca micro-icon, and status pill FIRST.
                let mut rx = wf - 12.0;
                if delta_tokens > 0 {
                    let dw = draw_delta_badge(
                        &mut view,
                        &mut text_items,
                        delta_tokens,
                        delta_alpha,
                        rx,
                        mid_y,
                        pad_f,
                        s,
                        pal,
                    );
                    rx -= dw + 5.0;
                }
                if lead.is_some_and(|a| a.is_orca) {
                    rx -= 10.0;
                    if let Some(oid) = canonical_brand_icon_id("orca") {
                        renderer.icons.draw_into(
                            &mut view,
                            oid,
                            is_dark,
                            pad_f + rx * s,
                            pad_f + (mid_y - 5.0) * s,
                            10.0 * s,
                        );
                    }
                    rx -= 4.0;
                }
                if let Some(a) = lead {
                    let st_lbl = status_pill_label(a);
                    let pv = phase_visual(a.phase, pal);
                    let pw = (estimate_text_width_dp(st_lbl, 10.0) + 12.0).max(40.0);
                    let px = rx - pw;
                    let ph = 18.0_f32;
                    let py = mid_y - ph * 0.5;
                    fill_rounded_rect(
                        &mut view,
                        pad_f + px * s,
                        pad_f + py * s,
                        pw * s,
                        ph * s,
                        (ph * 0.5) * s,
                        hex_rgba(pv.tint_hex, 255),
                    );
                    text_items.push((
                        st_lbl.to_string(),
                        px + 6.0,
                        py + 2.0,
                        pw - 8.0,
                        TextRole::BodyBold,
                        10.0,
                        hex_rgb(pv.text_hex),
                    ));
                    rx = px - 6.0;
                }
                // Middle slot: ONLY truncatable title.
                let title_x = 51.0_f32;
                let title_w = (rx - title_x).max(24.0);
                let raw_title = lead.map_or("等待中", |a| a.title.as_str());
                text_items.push((
                    fit_dp(&island_clean_title(raw_title), title_w, 11.5),
                    title_x,
                    mid_y - 8.0,
                    title_w,
                    TextRole::BodyBold,
                    11.5,
                    text_rgb,
                ));
            }
        } else {
            render_island_expanded(
                &mut view,
                &mut text_items,
                row_hits,
                pin_hit,
                footer_hit,
                state,
                renderer,
                pal,
                is_dark,
                wf,
                pad_f,
                s,
                pinned,
                pulse_phase,
                pulse_running,
                delta_tokens,
                delta_alpha,
                work_h_dp,
                tick_delta_secs,
                collapsed,
            );
        }

        for item in &mut text_items {
            item.1 += pad_dp;
            item.2 += pad_dp;
        }
        flush_text_rows_alpha(
            dib,
            pm,
            w,
            h,
            renderer.dwrite.as_ref(),
            &text_items,
            22.0,
            s,
        );
    })?;
    backing.present_layered(win, window_pos_from_content(pos, pad), 255)
}
