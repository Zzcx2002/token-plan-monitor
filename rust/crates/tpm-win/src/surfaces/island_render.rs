#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (Dynamic Island 2.0, `<= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{mix_rgb, SemanticPalette, DARK_PALETTE};

use super::island_geom::{
    delta_badge_width_dp, draw_island_brand_icon, idle_compact_layout_dp, is_idle_compact,
    island_clean_title, island_corner_radius_dp, rgb_color, rgb_tuple, status_pill_label,
    ISLAND_DARK,
};
use super::island_render_expanded::render_island_expanded;
use super::layered_shadow::{
    draw_layered_shadow, island_shadow_spec, pad_px as shadow_pad_px, window_pos_from_content,
    ShadowSpec, ISLAND_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha_centered, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_phase_icon, draw_ring_halo, draw_snap_indicator, draw_wave_bars};
use crate::render::layout_kit::{draw_resolved_icon_dp, phase_visual, IconRef};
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

pub(super) fn push_centered_text(items: &mut Vec<TextRow>, centered_mask: &mut u64, row: TextRow) {
    let idx = items.len();
    if idx < 64 {
        *centered_mask |= 1u64 << idx;
    }
    items.push(row);
}

pub(super) fn pill_border_color(phase: AgentPhase, pal: &SemanticPalette, approval: bool) -> Color {
    let alpha = if approval { 115 } else { 77 };
    hex_rgba(phase_visual(phase, pal).color_hex, alpha)
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_delta_badge(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    delta_tokens: u64,
    delta_alpha: f32,
    right_x_dp: f32,
    center_y_dp: f32,
    pad_f: f32,
    s: f32,
) -> f32 {
    if delta_tokens == 0 {
        return 0.0;
    }
    let dtxt = format!("+{}", format_tokens_compact(delta_tokens));
    let dw = delta_badge_width_dp(delta_tokens);
    let dx = right_x_dp - dw;
    let ph = 18.0_f32;
    let py = center_y_dp - ph * 0.5;
    let bg_a = (delta_alpha.clamp(0.55, 1.0) * 255.0).round() as u8;
    fill_rounded_rect(
        view,
        pad_f + dx * s,
        pad_f + py * s,
        dw * s,
        ph * s,
        (ph * 0.5) * s,
        rgb_color(ISLAND_DARK.delta_bg, bg_a),
    );
    push_centered_text(
        text_items,
        centered_mask,
        (
            dtxt,
            dx,
            py + 2.0,
            dw,
            TextRole::BodyBold,
            10.0,
            rgb_tuple(ISLAND_DARK.delta_text),
        ),
    );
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
    let is_dark = true;
    let pal = &DARK_PALETTE;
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
            ShadowSpec {
                max_alpha: ISLAND_DARK.shadow_max_alpha,
                ..island_shadow_spec(true)
            },
        );
        let sa = snap_alpha.clamp(0.0, 1.0);
        let border_rgb = mix_rgb(rgb_tuple(ISLAND_DARK.border), hex_rgb(pal.accent), sa);
        let bg_col = rgb_color(ISLAND_DARK.shell, 255);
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
        let mut centered_mask: u64 = 0;
        let (text_rgb, muted_rgb) = (hex_rgb(pal.text), hex_rgb(pal.muted));
        let wf = w_dp as f32;
        let hf = h_dp as f32;
        let mid_y = hf * 0.5;
        row_hits.clear();
        *footer_hit = None;

        if !expanded {
            if is_idle_compact(state, delta_tokens) {
                let tw = renderer
                    .dwrite
                    .as_ref()
                    .and_then(|d| {
                        d.measure_text_width_dp("等待中", TextRole::Body, 11.0, wf, 18.0, s)
                    })
                    .unwrap_or_else(|| estimate_text_width_dp("等待中", 11.0));
                let (icon_cx, text_x) = idle_compact_layout_dp(tw);
                draw_phase_indicator(
                    &mut view,
                    AgentPhase::Idle,
                    false,
                    0.0,
                    icon_cx,
                    mid_y,
                    8.0,
                    pad_f,
                    s,
                    bg_col,
                    pal,
                );
                text_items.push((
                    "等待中".to_string(),
                    text_x,
                    mid_y - 7.5,
                    (tw + 4.0).max(24.0),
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
                        pad_dp,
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
                        &mut centered_mask,
                        delta_tokens,
                        delta_alpha,
                        rx,
                        mid_y,
                        pad_f,
                        s,
                    );
                    rx -= dw + 5.0;
                }
                if lead.is_some_and(|a| a.is_orca) {
                    rx -= 10.0;
                    draw_resolved_icon_dp(
                        &mut view,
                        renderer.icons,
                        IconRef::Brand("orca"),
                        pad_dp + rx,
                        pad_dp + mid_y - 5.0,
                        10.0,
                        s,
                        is_dark,
                    );
                    rx -= 4.0;
                }
                if let Some(a) = lead {
                    let st_lbl = status_pill_label(a);
                    let pv = phase_visual(a.phase, pal);
                    let is_approval = a.phase == AgentPhase::WaitingApproval;
                    let pw = (estimate_text_width_dp(st_lbl, 10.0) + 12.0).max(40.0);
                    let px = rx - pw;
                    let ph = 18.0_f32;
                    let py = mid_y - ph * 0.5;
                    let (pill_bg, pill_fg, pill_role) = if is_approval {
                        (
                            rgb_color(ISLAND_DARK.approval_pill, 255),
                            rgb_tuple(ISLAND_DARK.approval_pill_text),
                            TextRole::BodyBold,
                        )
                    } else {
                        (
                            hex_rgba(pv.tint_hex, 255),
                            hex_rgb(pv.text_hex),
                            TextRole::Body,
                        )
                    };
                    fill_rounded_rect(
                        &mut view,
                        pad_f + px * s,
                        pad_f + py * s,
                        pw * s,
                        ph * s,
                        (ph * 0.5) * s,
                        pill_bg,
                    );
                    stroke_rounded_rect(
                        &mut view,
                        pad_f + px * s + 0.5,
                        pad_f + py * s + 0.5,
                        pw * s - 1.0,
                        ph * s - 1.0,
                        (ph * 0.5) * s - 0.5,
                        1.0,
                        pill_border_color(a.phase, pal, is_approval),
                    );
                    push_centered_text(
                        &mut text_items,
                        &mut centered_mask,
                        (
                            st_lbl.to_string(),
                            px,
                            py + 2.0,
                            pw,
                            pill_role,
                            10.0,
                            pill_fg,
                        ),
                    );
                    rx = px - 6.0;
                }
                // Middle slot: ONLY truncatable title.
                let title_x = 51.0_f32;
                let title_w = (rx - title_x).max(24.0);
                let raw_title = lead.map_or("等待中", |a| a.title.as_str());
                text_items.push((
                    fit_dp(&island_clean_title(raw_title), title_w, 12.0),
                    title_x,
                    mid_y - 8.0,
                    title_w,
                    TextRole::BodyBold,
                    12.0,
                    text_rgb,
                ));
            }
        } else {
            render_island_expanded(
                &mut view,
                &mut text_items,
                &mut centered_mask,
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
        flush_text_rows_alpha_centered(
            dib,
            pm,
            w,
            h,
            renderer.dwrite.as_ref(),
            &text_items,
            22.0,
            centered_mask,
            s,
        );
    })?;
    backing.present_layered(win, window_pos_from_content(pos, pad), 255)
}
