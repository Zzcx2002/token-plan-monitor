#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (Dynamic Island 2.0, `<= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{mix_rgb, SemanticPalette, DARK_PALETTE};

use super::island::draw_expanded_header;
use super::island_geom::{
    delta_badge_width_dp, draw_island_brand_icon, idle_compact_label, idle_compact_layout_for_w_dp,
    is_idle_compact, island_clean_title, island_corner_radius_dp, rgb_color, rgb_tuple, rgba_color,
    status_pill_label, ISLAND_BOT_CYAN_BG, ISLAND_BOT_CYAN_FG, ISLAND_DARK, ISLAND_SOFT,
};
use super::island_render_expanded::render_island_expanded;
use super::layered_shadow::{
    draw_layered_shadow, island_shadow_spec, pad_px as shadow_pad_px, window_pos_from_content,
    ShadowSpec, ISLAND_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::agent_phase_anim::{
    build_phase_slot, draw_agent_phase_icon, phase_anim_kind_for, PhaseSlotList, SlotBgSpec,
    MAX_ISLAND_PHASE_SLOTS,
};
use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_bot_glyph, draw_snap_indicator};
use crate::render::layout_kit::{
    draw_bordered_rounded_rect, draw_resolved_icon_dp, phase_visual, IconRef,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;

pub(super) use super::island_snap::{
    format_elapsed, pill_border_color, visible_rows_with_groups_keyed,
};

pub(super) fn push_centered_text(items: &mut Vec<TextRow>, centered_mask: &mut u64, row: TextRow) {
    let idx = items.len();
    if idx < 64 {
        *centered_mask |= 1u64 << idx;
    }
    items.push(row);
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
    let mut dtxt = String::with_capacity(12);
    dtxt.push('+');
    dtxt.push_str(&format_tokens_compact(delta_tokens));
    let dw = delta_badge_width_dp(delta_tokens);
    let dx = right_x_dp - dw;
    let ph = 18.0_f32;
    let py = center_y_dp - ph * 0.5;
    let bg_a = (delta_alpha.clamp(0.55, 1.0) * 255.0).round() as u8;
    crate::render::canvas::fill_rounded_rect(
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
    _pulse_running: bool,
    _pulse_phase: f32,
    cx_dp: f32,
    cy_dp: f32,
    icon_sz_dp: f32,
    pad_f: f32,
    s: f32,
    bg_col: Color,
    pal: &SemanticPalette,
    reduced: bool,
    snapshot: bool,
) {
    draw_agent_phase_icon(
        view,
        phase,
        pad_f + cx_dp * s,
        pad_f + cy_dp * s,
        icon_sz_dp,
        s,
        false,
        reduced,
        snapshot,
        bg_col,
        pal,
    );
}

#[allow(clippy::too_many_arguments, dead_code)]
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
    render_island_frame_morphed(
        win,
        backing,
        pos,
        scale,
        expanded,
        pinned,
        snap_alpha,
        pulse_phase,
        pulse_running,
        delta_tokens,
        delta_alpha,
        work_h_dp,
        tick_delta_secs,
        collapsed,
        row_hits,
        pin_hit,
        footer_hit,
        w_dp,
        h_dp,
        None,
        super::island::MorphStage::Settled,
        false,
        cfg!(feature = "ui-snapshot"),
        None,
        state,
        renderer,
    )
}

#[allow(clippy::too_many_arguments)]
pub(super) fn render_island_frame_morphed(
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
    radius_override_dp: Option<f32>,
    morph_stage: super::island::MorphStage,
    reduce_motion: bool,
    snapshot_mode: bool,
    mut phase_slots_out: Option<&mut PhaseSlotList<MAX_ISLAND_PHASE_SLOTS>>,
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
    backing.with_single_buffer(
        w,
        h,
        |mut view| {
            clear_active_rect(&mut view, w, h);
            let radius = radius_override_dp
                .unwrap_or_else(|| island_corner_radius_dp(expanded, h_dp as f32))
                .min(h_dp as f32 * 0.5)
                * s;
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
            let bg_col = rgb_color(ISLAND_SOFT.shell, 255);
            let border_col = if sa <= 0.01 {
                rgba_color(ISLAND_SOFT.outer_border)
            } else {
                let b_rgb = mix_rgb((255, 255, 255), hex_rgb(pal.accent), sa);
                let ba = (f32::from(ISLAND_SOFT.outer_border[3]) + 200.0 * sa)
                    .round()
                    .clamp(0.0, 255.0) as u8;
                Color::from_rgba8(b_rgb.0, b_rgb.1, b_rgb.2, ba)
            };
            fill_rounded_rect(
                &mut view, pad_f, pad_f, cw as f32, ch as f32, radius, bg_col,
            );
            stroke_rounded_rect(
                &mut view, pad_f, pad_f, cw as f32, ch as f32, radius, 1.0, border_col,
            );
            super::surface_chrome::stroke_smooth_top_rim(
                &mut view, pad_f, pad_f, cw as f32, radius, 16,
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

            let fade_alpha = match morph_stage {
                super::island::MorphStage::Settled => 1.0,
                super::island::MorphStage::Crossfade(a) => a.clamp(0.0, 1.0),
            };
            let show_expanded = expanded
                || matches!(morph_stage, super::island::MorphStage::Crossfade(a) if a > 0.005);
            let mut crossfade_body_y_px: Option<u32> = None;
            if fade_alpha <= 0.005 {
                if expanded && wf >= 120.0 && hf >= 40.0 {
                    let _ = draw_expanded_header(
                        &mut view,
                        &mut text_items,
                        &mut centered_mask,
                        pin_hit,
                        state,
                        pal,
                        wf,
                        pad_f,
                        pad_dp,
                        s,
                        pinned,
                        false,
                    );
                }
            } else if !show_expanded {
                if is_idle_compact(state, delta_tokens) {
                    let label = idle_compact_label(state.metered.today_tokens);
                    let tw = renderer
                        .dwrite
                        .as_ref()
                        .and_then(|d| {
                            d.measure_text_width_dp(&label, TextRole::Body, 11.0, wf, 18.0, s)
                        })
                        .unwrap_or_else(|| estimate_text_width_dp(&label, 11.0));
                    let (icon_cx, text_x) = idle_compact_layout_for_w_dp(wf, tw);
                    draw_app_icon(
                        &mut view,
                        pad_f + (icon_cx - 7.0) * s,
                        pad_f + (mid_y - 7.0) * s,
                        14.0 * s,
                        AppIconStatus::Ok,
                    );
                    text_items.push((
                        label,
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
                    // Left slot: arc-safe padding >= 17dp before icons; right-clamp <= pad + 30dp.
                    draw_phase_indicator(
                        &mut view,
                        phase,
                        pulse_running,
                        pulse_phase,
                        20.0,
                        mid_y,
                        10.0,
                        pad_f,
                        s,
                        bg_col,
                        pal,
                        reduce_motion,
                        snapshot_mode,
                    );
                    if let (Some(slots), Some(k)) = (
                        phase_slots_out.as_deref_mut(),
                        phase_anim_kind_for(phase, false),
                    ) {
                        if phase.is_pulsing() {
                            let clamp = [
                                (pad_f + 1.0).ceil() as i32,
                                (pad_f + 1.0).ceil() as i32,
                                ((pad_dp + 30.0) * s).floor() as i32,
                                (pad_f + ch as f32 - 1.0).floor() as i32,
                            ];
                            slots.push_slot(build_phase_slot(
                                k,
                                pad_f + 20.0 * s,
                                pad_f + mid_y * s,
                                10.0,
                                s,
                                true,
                                SlotBgSpec::Solid {
                                    rgb: ISLAND_SOFT.shell,
                                },
                                clamp,
                                [w, h],
                            ));
                        }
                    }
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
                    // Right slot: reserve non-truncating +Delta, Orca, Bot micro-icon, and status pill FIRST.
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
                    if lead.is_some_and(|a| a.is_bot && a.phase != AgentPhase::Idle) {
                        rx -= 14.0;
                        fill_rounded_rect(
                            &mut view,
                            pad_f + rx * s,
                            pad_f + (mid_y - 7.0) * s,
                            14.0 * s,
                            14.0 * s,
                            4.0 * s,
                            rgb_color(ISLAND_BOT_CYAN_BG, 255),
                        );
                        draw_bot_glyph(
                            &mut view,
                            pad_f + (rx + 7.0) * s,
                            pad_f + mid_y * s,
                            10.0 * s,
                            rgb_color(ISLAND_BOT_CYAN_FG, 255),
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
                        if is_approval {
                            draw_bordered_rounded_rect(
                                &mut view,
                                pad_f + px * s,
                                pad_f + py * s,
                                pw * s,
                                ph * s,
                                (ph * 0.5) * s,
                                1.0,
                                pill_bg,
                                pill_border_color(a.phase, pal, true),
                            );
                        } else {
                            fill_rounded_rect(
                                &mut view,
                                pad_f + px * s,
                                pad_f + py * s,
                                pw * s,
                                ph * s,
                                (ph * 0.5) * s,
                                pill_bg,
                            );
                        }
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
                if fade_alpha < 0.995 {
                    let y_dp = if expanded { 38.0 } else { 2.0 };
                    crossfade_body_y_px = Some((pad_f + y_dp * s).round().max(0.0) as u32);
                }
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
                    reduce_motion,
                    snapshot_mode,
                    phase_slots_out,
                    [w, h],
                );
            }

            for item in &mut text_items {
                item.1 += pad_dp;
                item.2 += pad_dp;
            }
            (
                text_items,
                centered_mask,
                crossfade_body_y_px,
                fade_alpha,
                radius,
            )
        },
        |dib, (text_items, centered_mask, crossfade_body_y_px, fade_alpha, radius)| {
            flush_text_rows_alpha(
                dib,
                renderer.dwrite.as_ref(),
                &text_items,
                22.0,
                centered_mask,
                s,
            );
            if let Some(y_start) = crossfade_body_y_px {
                super::island_pulse_dirty::blend_interior_to_shell(
                    dib,
                    ISLAND_SOFT.shell,
                    pad as u32,
                    cw,
                    ch,
                    y_start,
                    radius,
                    s,
                    fade_alpha,
                );
            }
        },
    )?;
    backing.present_layered(win, window_pos_from_content(pos, pad), 255)
}
