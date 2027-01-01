#![forbid(unsafe_code)]

//! Rendering helpers for `IslandSurface` (Dynamic Island 2.0, `<= 600 LOC`).

use std::collections::BTreeSet;

use tiny_skia::Color;
use tpm_core::presentation::mix_rgb;

use super::island::draw_expanded_header;
use super::island_geom::{
    island_corner_radius_dp, rgb_color, rgba_color, ISLAND_DARK, ISLAND_SOFT,
};
use super::island_render_collapsed::draw_collapsed_island_body;
use super::island_render_expanded::render_island_expanded;
use super::layered_shadow::{
    draw_layered_shadow, island_shadow_spec, pad_px as shadow_pad_px, window_pos_from_content,
    ShadowSpec, ISLAND_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, SharedRenderer,
    SurfaceBacking, TextRow,
};
use crate::render::agent_phase_anim::{PhaseSlotList, MAX_ISLAND_PHASE_SLOTS};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::draw_snap_indicator;
use crate::state::ViewState;
use crate::win32_sys::window::Win32Window;

pub(super) use super::island_render_collapsed::draw_delta_badge;
pub(super) use super::island_snap::{format_elapsed, visible_rows_with_groups_keyed};

pub(super) fn push_centered_text(items: &mut Vec<TextRow>, centered_mask: &mut u64, row: TextRow) {
    let idx = items.len();
    if idx < 64 {
        *centered_mask |= 1u64 << idx;
    }
    items.push(row);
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
    let mut dummy_tips = Vec::new();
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
        &mut dummy_tips,
        None,
        pin_hit,
        footer_hit,
        w_dp,
        h_dp,
        None,
        super::island::MorphStage::Settled,
        false,
        cfg!(feature = "ui-snapshot"),
        None,
        false,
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
    tooltip_hits: &mut Vec<([f32; 4], String)>,
    hover_pos_dp: Option<(f32, f32)>,
    pin_hit: &mut (f64, f64, f64, f64),
    footer_hit: &mut Option<(f64, f64)>,
    w_dp: f64,
    h_dp: f64,
    radius_override_dp: Option<f32>,
    morph_stage: super::island::MorphStage,
    reduce_motion: bool,
    snapshot_mode: bool,
    phase_slots_out: Option<&mut PhaseSlotList<MAX_ISLAND_PHASE_SLOTS>>,
    pressed: bool,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    let is_dark = true;
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
    let pal = crate::render::palette_presets::resolve_palette_preset(true, pid);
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
            let p_in = if pressed { 0.5_f32 } else { 0.0 };
            let bg_rgb = if pressed {
                let s0 = (
                    ISLAND_SOFT.shell[0],
                    ISLAND_SOFT.shell[1],
                    ISLAND_SOFT.shell[2],
                );
                let m = mix_rgb(s0, (255, 255, 255), 0.04);
                [m.0, m.1, m.2]
            } else {
                ISLAND_SOFT.shell
            };
            let bg_col = rgb_color(bg_rgb, 255);
            let border_col = if sa <= 0.01 {
                if pid == crate::state_dashboard::PaletteId::Hc {
                    Color::from_rgba8(0x9A, 0xA0, 0xB0, 255)
                } else {
                    let mut b = ISLAND_SOFT.outer_border;
                    if pressed {
                        b[3] = b[3].saturating_add(36);
                    }
                    rgba_color(b)
                }
            } else {
                let b_rgb = mix_rgb((255, 255, 255), hex_rgb(pal.accent), sa);
                let ba = (f32::from(ISLAND_SOFT.outer_border[3]) + 200.0 * sa)
                    .round()
                    .clamp(0.0, 255.0) as u8;
                Color::from_rgba8(b_rgb.0, b_rgb.1, b_rgb.2, ba)
            };
            let r_adj = (radius - p_in).max(0.0);
            fill_rounded_rect(
                &mut view,
                pad_f + p_in,
                pad_f + p_in,
                (cw as f32 - p_in * 2.0).max(1.0),
                (ch as f32 - p_in * 2.0).max(1.0),
                r_adj,
                bg_col,
            );
            stroke_rounded_rect(
                &mut view,
                pad_f + p_in,
                pad_f + p_in,
                (cw as f32 - p_in * 2.0).max(1.0),
                (ch as f32 - p_in * 2.0).max(1.0),
                r_adj,
                1.0,
                border_col,
            );
            super::surface_chrome::stroke_smooth_top_rim(
                &mut view,
                pad_f + p_in,
                pad_f + p_in,
                (cw as f32 - p_in * 2.0).max(1.0),
                r_adj,
                16,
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
            let wf = w_dp as f32;
            let hf = h_dp as f32;
            let mid_y = hf * 0.5;
            row_hits.clear();
            tooltip_hits.clear();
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
                draw_collapsed_island_body(
                    &mut view,
                    &mut text_items,
                    &mut centered_mask,
                    state,
                    renderer,
                    pal,
                    wf,
                    ch,
                    mid_y,
                    pad_f,
                    pad_dp,
                    s,
                    bg_col,
                    pulse_running,
                    pulse_phase,
                    delta_tokens,
                    delta_alpha,
                    reduce_motion,
                    snapshot_mode,
                    phase_slots_out,
                    [w, h],
                    tooltip_hits,
                );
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
                    tooltip_hits,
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

            if let Some((hx, hy)) = hover_pos_dp {
                if let Some((_, line)) = tooltip_hits.iter().rev().find(|(r, _)| {
                    hx >= r[0] && hx <= r[0] + r[2] && hy >= r[1] && hy <= r[1] + r[3]
                }) {
                    super::card_tooltip::paint_surface_hover_tooltip(
                        &mut view,
                        &mut text_items,
                        line,
                        hx,
                        hy,
                        wf,
                        hf,
                        pad_dp,
                        s,
                        true,
                    );
                }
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
