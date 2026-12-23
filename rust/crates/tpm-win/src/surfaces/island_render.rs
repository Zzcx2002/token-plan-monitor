#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (split to keep `island.rs <= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{island_max_rows, resolve_palette, SemanticPalette};

use super::island::ISLAND_OUTER_RADIUS_DP;
use super::{clear_active_rect, dp_to_px, hex_rgb, hex_rgba, SharedRenderer, SurfaceBacking};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{
    draw_branch_rail, draw_phase_icon, draw_ring_halo, draw_snap_indicator, draw_wave_bars,
    PhaseIconKind,
};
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

#[allow(clippy::too_many_arguments)]
pub(super) fn render_island_frame(
    win: &Win32Window,
    backing: &mut SurfaceBacking,
    pos: (i32, i32),
    scale: f64,
    expanded: bool,
    pinned: bool,
    snapped: bool,
    pulse_phase: f32,
    pulse_running: bool,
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
    let w = dp_to_px(w_dp, scale) as u32;
    let h = dp_to_px(h_dp, scale) as u32;
    let (dib, pm) = backing.ensure(w, h)?;
    clear_active_rect(pm, w, h);

    let mut view: PixmapMut<'_> = pm.as_mut();
    let radius = (ISLAND_OUTER_RADIUS_DP as f32) * s;
    let border_col = if snapped {
        hex_rgba(pal.accent, 255)
    } else {
        hex_rgba(pal.island_border, 255)
    };
    let bg_col = hex_rgba(pal.island_surface, 255);
    fill_rounded_rect(&mut view, 0.0, 0.0, w as f32, h as f32, radius, bg_col);
    stroke_rounded_rect(
        &mut view,
        0.5,
        0.5,
        w as f32 - 1.0,
        h as f32 - 1.0,
        radius,
        1.0,
        border_col,
    );
    if snapped {
        draw_snap_indicator(
            &mut view,
            w as f32 * 0.5,
            4.0 * s,
            s,
            hex_rgba(pal.accent, 220),
        );
    }

    type TextRow = (String, f32, f32, f32, TextRole, f32, (u8, u8, u8));
    let mut text_items: Vec<TextRow> = Vec::new();
    let text_rgb = hex_rgb(pal.text);
    let muted_rgb = hex_rgb(pal.muted);
    let accent_rgb = hex_rgb(pal.accent);
    row_hits.clear();
    *footer_hit = None;

    if !expanded {
        let lead = state.agents.first();
        let (kind, col, label) = if let Some(a) = lead {
            let (k, c) = phase_style(&a.phase, pal);
            (k, c, format!("{} · {}", a.title, a.status_text))
        } else {
            (
                PhaseIconKind::Idle,
                hex_rgba(pal.status_muted_dot, 255),
                "无活跃会话".to_string(),
            )
        };
        if lead.is_some_and(|a| a.phase == AgentPhase::Running) && pulse_running {
            let bars = [
                (4.0 + 4.0 * (pulse_phase * std::f32::consts::TAU).sin().abs()) * s,
                (5.0 + 5.0 * ((pulse_phase + 0.33) * std::f32::consts::TAU).sin().abs()) * s,
                (4.0 + 4.0 * ((pulse_phase + 0.66) * std::f32::consts::TAU).sin().abs()) * s,
            ];
            draw_wave_bars(&mut view, 13.0 * s, h as f32 * 0.5, &bars, col);
        } else {
            if lead.is_some_and(|a| a.phase.is_pulsing()) && pulse_running {
                draw_ring_halo(
                    &mut view,
                    18.0 * s,
                    h as f32 * 0.5,
                    6.0 * s,
                    pulse_phase,
                    col,
                );
            }
            draw_phase_icon(
                &mut view,
                18.0 * s,
                h as f32 * 0.5,
                10.0 * s,
                kind,
                col,
                bg_col,
            );
        }
        if let Some(a) = lead {
            renderer.icons.draw_into(
                &mut view,
                &a.brand_id,
                is_dark,
                30.0 * s,
                (h as f32 - 16.0 * s) * 0.5,
                16.0 * s,
            );
        }
        text_items.push((
            label,
            52.0,
            8.0,
            w_dp as f32 - 64.0,
            TextRole::Body,
            11.5,
            text_rgb,
        ));
    } else {
        let max_rows = island_max_rows(work_h_dp);
        let mut cy_dp: f32 = 10.0;
        let pin_x: f32 = w_dp as f32 - 30.0;
        *pin_hit = (
            pin_x as f64,
            (cy_dp - 2.0) as f64,
            w_dp - 8.0,
            (cy_dp + 18.0) as f64,
        );
        if pinned {
            fill_rounded_rect(
                &mut view,
                pin_x * s,
                (cy_dp - 1.0) * s,
                20.0 * s,
                18.0 * s,
                4.0 * s,
                hex_rgba(pal.accent, 52),
            );
        }
        crate::render::menu_icons::draw_menu_icon(
            &mut view,
            (pin_x + 10.0) * s,
            (cy_dp + 8.0) * s,
            12.0 * s,
            crate::render::menu_icons::MenuIconKind::Pin,
            if pinned {
                hex_rgba(pal.accent, 255)
            } else {
                hex_rgba(pal.muted, 255)
            },
        );
        text_items.push((
            format!(
                "Agent 活跃 · {} 个会话",
                state.agents.len() + state.agent_overflow
            ),
            12.0,
            cy_dp,
            w_dp as f32 - 48.0,
            TextRole::BodyBold,
            12.0,
            text_rgb,
        ));
        cy_dp += 22.0;

        let visible_rows = visible_rows_with_groups(&state.agents, collapsed);
        for (row, parent_key) in visible_rows.iter().take(max_rows) {
            let row_h_dp = if row.is_subagent { 24.0 } else { 26.0 };
            let x_off_dp = if row.is_subagent { 24.0 } else { 10.0 };
            let row_bg = if row.is_subagent {
                hex_rgba(pal.subagent_surface, 255)
            } else {
                bg_col
            };
            if !row.is_subagent && row.subagent_count > 0 {
                row_hits.push((
                    cy_dp as f64,
                    (cy_dp + row_h_dp) as f64,
                    parent_key.clone().unwrap_or_default(),
                ));
            }
            if row.is_subagent {
                fill_rounded_rect(
                    &mut view,
                    x_off_dp * s,
                    (cy_dp + 1.0) * s,
                    (w_dp as f32 - x_off_dp - 10.0) * s,
                    (row_h_dp - 3.0) * s,
                    6.0 * s,
                    row_bg,
                );
                draw_branch_rail(
                    &mut view,
                    10.0 * s,
                    cy_dp * s,
                    row_h_dp * s,
                    s,
                    row.is_last_child,
                    hex_rgba(pal.subagent_rail, 255),
                );
            }
            let (kind, col) = phase_style(&row.phase, pal);
            if row.phase == AgentPhase::Running && pulse_running {
                let bars = [
                    (3.0 + 3.0 * (pulse_phase * std::f32::consts::TAU).sin().abs()) * s,
                    (4.0 + 4.0 * ((pulse_phase + 0.35) * std::f32::consts::TAU).sin().abs()) * s,
                    (3.0 + 3.0 * ((pulse_phase + 0.70) * std::f32::consts::TAU).sin().abs()) * s,
                ];
                draw_wave_bars(
                    &mut view,
                    (x_off_dp + 3.0) * s,
                    (cy_dp + row_h_dp * 0.5) * s,
                    &bars,
                    col,
                );
            } else {
                if row.phase.is_pulsing() && pulse_running {
                    draw_ring_halo(
                        &mut view,
                        (x_off_dp + 8.0) * s,
                        (cy_dp + row_h_dp * 0.5) * s,
                        5.0 * s,
                        pulse_phase,
                        col,
                    );
                }
                draw_phase_icon(
                    &mut view,
                    (x_off_dp + 8.0) * s,
                    (cy_dp + row_h_dp * 0.5) * s,
                    9.0 * s,
                    kind,
                    col,
                    row_bg,
                );
            }
            renderer.icons.draw_into(
                &mut view,
                &row.brand_id,
                is_dark,
                (x_off_dp + 18.0) * s,
                (cy_dp + (row_h_dp - 14.0) * 0.5) * s,
                14.0 * s,
            );
            let elapsed_txt = format_elapsed(row, tick_delta_secs);
            let elapsed_w = (elapsed_txt.chars().count() as f32 * 6.5).clamp(28.0, 52.0);
            let title_x = x_off_dp + 36.0;
            let title_max_w = (w_dp as f32 - title_x - elapsed_w - 16.0).max(40.0);
            let mut label = if row.is_subagent {
                if row.subagent_kind.is_empty() {
                    row.title.clone()
                } else {
                    format!("[{}] {}", row.subagent_kind, row.title)
                }
            } else {
                row.title.clone()
            };
            if !row.is_subagent && row.subagent_count > 0 {
                label.push_str(&format!(" · {} 子", row.subagent_count));
                crate::render::icons::draw_chevron(
                    &mut view,
                    (w_dp as f32 - 14.0 - elapsed_w) * s,
                    (cy_dp + row_h_dp * 0.5) * s,
                    8.0 * s,
                    !collapsed.contains(&row.title),
                    hex_rgba(pal.muted, 255),
                );
            }
            text_items.push((
                label,
                title_x,
                cy_dp + 4.0,
                title_max_w,
                TextRole::BodyBold,
                11.0,
                if row.is_subagent {
                    hex_rgb(pal.subagent)
                } else {
                    text_rgb
                },
            ));
            text_items.push((
                elapsed_txt,
                w_dp as f32 - 10.0 - elapsed_w,
                cy_dp + 5.0,
                elapsed_w,
                TextRole::Numeric,
                10.0,
                muted_rgb,
            ));
            cy_dp += row_h_dp;
        }

        // Top-3 models & live tok/s summary strip when metered data exists.
        if let Some(m3) = state.m3.as_ref() {
            if !m3.metered_models.is_empty() || state.metered.live_tok_s > 0.0 {
                let names: Vec<String> = m3
                    .metered_models
                    .iter()
                    .take(3)
                    .map(|m| m.display_name.clone())
                    .collect();
                let rate = if state.metered.live_tok_s > 0.0 {
                    format!("{:.1} tok/s · ", state.metered.live_tok_s)
                } else {
                    String::new()
                };
                text_items.push((
                    format!("{rate}{}", names.join(" / ")),
                    12.0,
                    cy_dp + 1.0,
                    w_dp as f32 - 24.0,
                    TextRole::Numeric,
                    9.5,
                    muted_rgb,
                ));
                cy_dp += 15.0;
            }
        }

        let extra_overflow = state.agent_overflow + visible_rows.len().saturating_sub(max_rows);
        if extra_overflow > 0 {
            *footer_hit = Some((cy_dp as f64, (cy_dp + 20.0) as f64));
            let ftxt = format!("另有 {extra_overflow} 个会话 · 查看全部");
            text_items.push((
                ftxt,
                12.0,
                cy_dp + 2.0,
                w_dp as f32 - 42.0,
                TextRole::Body,
                10.5,
                accent_rgb,
            ));
            crate::render::icons::draw_arrow_right(
                &mut view,
                (w_dp as f32 - 20.0) * s,
                (cy_dp + 10.0) * s,
                9.0 * s,
                hex_rgba(pal.accent, 255),
            );
        }
    }

    let (pw, ph) = (pm.width(), pm.height());
    if let Some(dw) = renderer.dwrite.as_ref() {
        for (text, x, y, mw, role, font_px, rgb) in &text_items {
            let _ = dw.draw_text_grayscale_dpi(
                pm.data_mut(),
                pw,
                ph,
                text,
                *x,
                *y,
                *mw,
                22.0,
                *role,
                *font_px,
                s,
                (rgb.0, rgb.1, rgb.2, 255),
            );
        }
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
    } else {
        dib.copy_from_rgba_premul_strided(pm.data(), pw, w, h);
        for (text, x, y, _, _, font_px, rgb) in &text_items {
            let _ = dib.draw_gdi_fallback_text_alpha(
                text,
                (*x * s) as i32,
                (*y * s) as i32,
                (*font_px * s).round() as i32,
                (rgb.0, rgb.1, rgb.2, 255),
                false,
            );
        }
    }
    backing.present_layered(win, pos, 255)
}

fn phase_style(phase: &AgentPhase, pal: &SemanticPalette) -> (PhaseIconKind, Color) {
    match phase {
        AgentPhase::Waiting => (
            PhaseIconKind::Waiting,
            hex_rgba(pal.status_waiting_dot, 255),
        ),
        AgentPhase::WaitingApproval => (
            PhaseIconKind::WaitingApproval,
            hex_rgba(pal.status_warning_dot, 255),
        ),
        AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
        AgentPhase::Completed => (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255)),
        AgentPhase::Error => (PhaseIconKind::Error, hex_rgba(pal.status_error_dot, 255)),
        AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
    }
}
