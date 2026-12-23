#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (split to keep `island.rs <= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{island_max_rows, resolve_palette, SemanticPalette};

use super::island::ISLAND_OUTER_RADIUS_DP;
use super::layered_shadow::{
    draw_layered_shadow, island_shadow_spec, pad_px as shadow_pad_px, window_pos_from_content,
    ISLAND_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::main_window::controls::format_tokens_compact;
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{
    draw_branch_rail, draw_phase_icon, draw_ring_halo, draw_snap_indicator, draw_wave_bars,
    PhaseIconKind,
};
use crate::state::{AgentPhase, AgentRowView, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;
use tpm_core::presentation::mix_rgb;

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
        let radius = (ISLAND_OUTER_RADIUS_DP as f32) * s;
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
        let border_col = Color::from_rgba8(border_rgb.0, border_rgb.1, border_rgb.2, 255);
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
            radius,
            1.0,
            border_col,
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
        let text_rgb = hex_rgb(pal.text);
        let muted_rgb = hex_rgb(pal.muted);
        let accent_rgb = hex_rgb(pal.accent);
        row_hits.clear();
        *footer_hit = None;

        if !expanded {
            let lead = state.agents.first();
            let (kind, col, label) = if let Some(a) = lead {
                let (k, c) = phase_style(&a.phase, pal);
                let st = a.status_text.trim();
                let text = if st.is_empty() || st == a.title.trim() || a.title.contains(st) {
                    a.title.clone()
                } else {
                    format!("{} · {st}", a.title)
                };
                (k, c, text)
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
                draw_wave_bars(
                    &mut view,
                    pad_f + 13.0 * s,
                    pad_f + ch as f32 * 0.5,
                    &bars,
                    col,
                );
            } else {
                if lead.is_some_and(|a| a.phase.is_pulsing()) && pulse_running {
                    draw_ring_halo(
                        &mut view,
                        pad_f + 18.0 * s,
                        pad_f + ch as f32 * 0.5,
                        6.0 * s,
                        pulse_phase,
                        col,
                    );
                }
                draw_phase_icon(
                    &mut view,
                    pad_f + 18.0 * s,
                    pad_f + ch as f32 * 0.5,
                    10.0 * s,
                    kind,
                    col,
                    bg_col,
                );
            }
            if let Some(a) = lead {
                super::card_chrome::draw_brand_or_fallback(
                    &mut view,
                    renderer.icons,
                    &a.brand_id,
                    is_dark,
                    pad_f + 30.0 * s,
                    pad_f + (ch as f32 - 16.0 * s) * 0.5,
                    16.0 * s,
                    hex_rgba(pal.muted, 220),
                );
            }
            let delta_reserve = if delta_tokens > 0 { 52.0_f32 } else { 0.0_f32 };
            let collapsed_orca = lead.is_some_and(|a| a.is_orca);
            let orca_ind_reserve = if collapsed_orca { 16.0_f32 } else { 0.0_f32 };
            text_items.push((
                label,
                52.0,
                8.0,
                (w_dp as f32 - 64.0 - delta_reserve - orca_ind_reserve).max(40.0),
                TextRole::Body,
                11.5,
                text_rgb,
            ));
            if collapsed_orca {
                let ox = w_dp as f32 - 10.0 - delta_reserve - 11.0;
                if let Some(oid) = tpm_core::presentation::brand::canonical_brand_icon_id("orca") {
                    renderer.icons.draw_into(
                        &mut view,
                        oid,
                        is_dark,
                        pad_f + ox * s,
                        pad_f + (ch as f32 - 10.0 * s) * 0.5,
                        10.0 * s,
                    );
                }
            }
            if delta_tokens > 0 {
                let dtxt = format!("+{}", format_tokens_compact(delta_tokens));
                let dw = (dtxt.chars().count() as f32 * 6.5).clamp(28.0, 48.0);
                let dx = w_dp as f32 - 10.0 - dw;
                let bg_a = (delta_alpha.clamp(0.15, 1.0) * 60.0).round() as u8;
                fill_rounded_rect(
                    &mut view,
                    pad_f + (dx - 3.0) * s,
                    pad_f + 9.0 * s,
                    (dw + 6.0) * s,
                    16.0 * s,
                    4.0 * s,
                    hex_rgba(pal.accent, bg_a),
                );
                text_items.push((dtxt, dx, 10.0, dw, TextRole::NumericBold, 10.0, accent_rgb));
            }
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
                    pad_f + pin_x * s,
                    pad_f + (cy_dp - 1.0) * s,
                    20.0 * s,
                    18.0 * s,
                    4.0 * s,
                    hex_rgba(pal.accent, 52),
                );
            }
            crate::render::menu_icons::draw_menu_icon(
                &mut view,
                pad_f + (pin_x + 10.0) * s,
                pad_f + (cy_dp + 8.0) * s,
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
                        pad_f + x_off_dp * s,
                        pad_f + (cy_dp + 1.0) * s,
                        (w_dp as f32 - x_off_dp - 10.0) * s,
                        (row_h_dp - 3.0) * s,
                        6.0 * s,
                        row_bg,
                    );
                    draw_branch_rail(
                        &mut view,
                        pad_f + 10.0 * s,
                        pad_f + cy_dp * s,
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
                        (4.0 + 4.0 * ((pulse_phase + 0.35) * std::f32::consts::TAU).sin().abs())
                            * s,
                        (3.0 + 3.0 * ((pulse_phase + 0.70) * std::f32::consts::TAU).sin().abs())
                            * s,
                    ];
                    draw_wave_bars(
                        &mut view,
                        pad_f + (x_off_dp + 3.0) * s,
                        pad_f + (cy_dp + row_h_dp * 0.5) * s,
                        &bars,
                        col,
                    );
                } else {
                    if row.phase.is_pulsing() && pulse_running {
                        draw_ring_halo(
                            &mut view,
                            pad_f + (x_off_dp + 8.0) * s,
                            pad_f + (cy_dp + row_h_dp * 0.5) * s,
                            5.0 * s,
                            pulse_phase,
                            col,
                        );
                    }
                    draw_phase_icon(
                        &mut view,
                        pad_f + (x_off_dp + 8.0) * s,
                        pad_f + (cy_dp + row_h_dp * 0.5) * s,
                        9.0 * s,
                        kind,
                        col,
                        row_bg,
                    );
                }
                super::card_chrome::draw_brand_or_fallback(
                    &mut view,
                    renderer.icons,
                    &row.brand_id,
                    is_dark,
                    pad_f + (x_off_dp + 18.0) * s,
                    pad_f + (cy_dp + (row_h_dp - 14.0) * 0.5) * s,
                    14.0 * s,
                    hex_rgba(pal.muted, 220),
                );
                let elapsed_txt = format_elapsed(row, tick_delta_secs);
                let elapsed_slot_w = 46.0_f32;
                let elapsed_tw =
                    crate::main_window::controls::estimate_text_width_dp(&elapsed_txt, 10.0)
                        .min(elapsed_slot_w);
                let elapsed_x = w_dp as f32 - 10.0 - elapsed_tw;
                let has_chev = !row.is_subagent && row.subagent_count > 0;
                let chev_reserve = if has_chev { 18.0 } else { 0.0 };
                let orca_pill_w = 44.0_f32;
                let orca_reserve = if row.is_orca { orca_pill_w + 6.0 } else { 0.0 };
                let title_x = x_off_dp + 36.0;
                let title_max_w =
                    (w_dp as f32 - title_x - elapsed_slot_w - chev_reserve - orca_reserve - 16.0)
                        .max(40.0);
                let mut label = if row.is_subagent {
                    if row.subagent_kind.is_empty() {
                        row.title.clone()
                    } else {
                        format!("[{}] {}", row.subagent_kind, row.title)
                    }
                } else {
                    row.title.clone()
                };
                if has_chev {
                    label.push_str(&format!(" · {} 子", row.subagent_count));
                    crate::render::icons::draw_chevron(
                        &mut view,
                        pad_f + (w_dp as f32 - 18.0 - elapsed_slot_w) * s,
                        pad_f + (cy_dp + row_h_dp * 0.5) * s,
                        8.0 * s,
                        !collapsed.contains(&row.title),
                        hex_rgba(pal.muted, 255),
                    );
                }
                if row.is_orca {
                    let ox = w_dp as f32 - 12.0 - elapsed_slot_w - chev_reserve - orca_pill_w;
                    let oy = cy_dp + (row_h_dp - 16.0) * 0.5;
                    fill_rounded_rect(
                        &mut view,
                        pad_f + ox * s,
                        pad_f + oy * s,
                        orca_pill_w * s,
                        16.0 * s,
                        8.0 * s,
                        hex_rgba(pal.subagent_surface, 220),
                    );
                    if let Some(oid) =
                        tpm_core::presentation::brand::canonical_brand_icon_id("orca")
                    {
                        renderer.icons.draw_into(
                            &mut view,
                            oid,
                            is_dark,
                            pad_f + (ox + 4.0) * s,
                            pad_f + (oy + 3.0) * s,
                            10.0 * s,
                        );
                    }
                    text_items.push((
                        "Orca".to_string(),
                        ox + 16.0,
                        oy + 1.5,
                        orca_pill_w - 19.0,
                        TextRole::BodyBold,
                        10.0,
                        hex_rgb(pal.subagent),
                    ));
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
                    elapsed_x,
                    cy_dp + 5.0,
                    elapsed_tw + 2.0,
                    TextRole::Numeric,
                    10.0,
                    muted_rgb,
                ));
                cy_dp += row_h_dp;
            }

            // Top-3 models & live tok/s summary strip when metered data exists.
            let mut drew_top3 = false;
            if let Some(m3) = state.m3.as_ref() {
                if !m3.metered_models.is_empty()
                    || state.metered.live_tok_s > 0.0
                    || delta_tokens > 0
                {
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
                    let d_tail = if delta_tokens > 0 {
                        format!(" +{}", format_tokens_compact(delta_tokens))
                    } else {
                        String::new()
                    };
                    text_items.push((
                        format!("{rate}{}{d_tail}", names.join(" / ")),
                        12.0,
                        cy_dp + 1.0,
                        w_dp as f32 - 24.0,
                        TextRole::Numeric,
                        9.5,
                        if delta_tokens > 0 {
                            accent_rgb
                        } else {
                            muted_rgb
                        },
                    ));
                    cy_dp += 15.0;
                    drew_top3 = true;
                }
            }

            let extra_overflow = state.agent_overflow + visible_rows.len().saturating_sub(max_rows);
            if extra_overflow > 0 {
                if drew_top3 {
                    cy_dp += 3.0;
                }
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
                    pad_f + (w_dp as f32 - 20.0) * s,
                    pad_f + (cy_dp + 10.0) * s,
                    9.0 * s,
                    hex_rgba(pal.accent, 255),
                );
            }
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
        AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
    }
}
