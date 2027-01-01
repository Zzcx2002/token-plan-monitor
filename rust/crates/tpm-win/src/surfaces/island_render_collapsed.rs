#![forbid(unsafe_code)]

//! Collapsed pill body and phase indicator rendering (split from `island_render.rs`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::SemanticPalette;

use super::island_geom::{
    delta_badge_width_dp, draw_island_brand_icon, idle_compact_label, idle_compact_layout_for_w_dp,
    is_idle_compact, rgb_color, rgb_tuple, ISLAND_BOT_CYAN_BG, ISLAND_BOT_CYAN_FG, ISLAND_DARK,
    ISLAND_SOFT,
};
use super::island_render::push_centered_text;
use super::island_snap::pill_border_color;
use super::island_title::{compute_collapsed_layout, ISLAND_WAITING_FG, ISLAND_WAITING_SHELL_BG};
use super::{hex_rgb, hex_rgba, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, format_tokens_compact};
use crate::render::agent_phase_anim::{
    build_phase_slot_mode, draw_agent_phase_icon_mode, phase_anim_kind_for, PhaseColorMode,
    PhaseSlotList, SlotBgSpec, MAX_ISLAND_PHASE_SLOTS,
};
use crate::render::app_icon::{draw_app_icon_variant, AppIconVariant};
use crate::render::canvas::fill_rounded_rect;
use crate::render::icons::draw_bot_glyph;
use crate::render::layout_kit::{
    draw_bordered_rounded_rect, draw_resolved_icon_dp, phase_visual, IconRef,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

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
    _pulse_running: bool,
    _pulse_phase: f32,
    cx_dp: f32,
    cy_dp: f32,
    icon_sz_dp: f32,
    pad_f: f32,
    s: f32,
    _bg_col: Color,
    _pal: &SemanticPalette,
    reduced: bool,
    snapshot: bool,
) {
    draw_agent_phase_icon_mode(
        view,
        phase,
        pad_f + cx_dp * s,
        pad_f + cy_dp * s,
        icon_sz_dp,
        s,
        false,
        reduced,
        snapshot,
        PhaseColorMode::StdDark,
    );
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_collapsed_island_body(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    wf: f32,
    ch: u32,
    mid_y: f32,
    pad_f: f32,
    pad_dp: f32,
    s: f32,
    bg_col: Color,
    pulse_running: bool,
    pulse_phase: f32,
    delta_tokens: u64,
    delta_alpha: f32,
    reduce_motion: bool,
    snapshot_mode: bool,
    phase_slots_out: Option<&mut PhaseSlotList<MAX_ISLAND_PHASE_SLOTS>>,
    surf_px: [u32; 2],
    tooltip_hits: &mut Vec<([f32; 4], String)>,
) {
    let is_dark = true;
    let (text_rgb, muted_rgb) = (hex_rgb(pal.text), hex_rgb(pal.muted));
    if is_idle_compact(state, delta_tokens) {
        let label = idle_compact_label(state.metered.today_tokens);
        let tw = renderer
            .dwrite
            .as_ref()
            .and_then(|d| d.measure_text_width_dp(&label, TextRole::Body, 11.0, wf, 18.0, s))
            .unwrap_or_else(|| estimate_text_width_dp(&label, 11.0));
        let (icon_cx, text_x) = idle_compact_layout_for_w_dp(wf, tw);
        draw_app_icon_variant(
            view,
            pad_f + (icon_cx - 7.0) * s,
            pad_f + (mid_y - 7.0) * s,
            14.0 * s,
            AppIconVariant::Deep,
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
        return;
    }
    let lead = state.agents.first();
    if let Some(host) = lead
        .and_then(|a| crate::render::remote_pill::normalized_remote_host(a.remote_host.as_deref()))
    {
        tooltip_hits.push((
            [0.0, 0.0, wf, ch as f32 / s],
            crate::render::remote_pill::remote_host_tooltip_line(host),
        ));
    }
    let phase = lead.map_or(AgentPhase::Idle, |a| a.phase);
    draw_phase_indicator(
        view,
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
    if let (Some(slots), Some(k)) = (phase_slots_out, phase_anim_kind_for(phase, false)) {
        if phase.is_pulsing() {
            let clamp = [
                (pad_f + 1.0).ceil() as i32,
                (pad_f + 1.0).ceil() as i32,
                ((pad_dp + 30.0) * s).floor() as i32,
                (pad_f + ch as f32 - 1.0).floor() as i32,
            ];
            slots.push_slot(build_phase_slot_mode(
                k,
                pad_f + 20.0 * s,
                pad_f + mid_y * s,
                10.0,
                s,
                PhaseColorMode::StdDark,
                SlotBgSpec::Solid {
                    rgb: ISLAND_SOFT.shell,
                },
                clamp,
                surf_px,
            ));
        }
    }
    if let Some(a) = lead {
        draw_island_brand_icon(
            view,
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
    let mut rx = wf - 12.0;
    if delta_tokens > 0 {
        let dw = draw_delta_badge(
            view,
            text_items,
            centered_mask,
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
            view,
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
            view,
            pad_f + rx * s,
            pad_f + (mid_y - 7.0) * s,
            14.0 * s,
            14.0 * s,
            4.0 * s,
            rgb_color(ISLAND_BOT_CYAN_BG, 255),
        );
        draw_bot_glyph(
            view,
            pad_f + (rx + 7.0) * s,
            pad_f + mid_y * s,
            10.0 * s,
            rgb_color(ISLAND_BOT_CYAN_FG, 255),
        );
        rx -= 4.0;
    }
    let layout = compute_collapsed_layout(state, delta_tokens, renderer.icons);
    if let Some(a) = lead {
        let st_lbl = layout.pill_label;
        let pv = phase_visual(a.phase, pal);
        let is_approval = a.phase == AgentPhase::WaitingApproval;
        let is_waiting = matches!(a.phase, AgentPhase::Waiting | AgentPhase::Idle);
        let pw = layout.pill_w;
        let px = rx - pw;
        let ph = 18.0_f32;
        let py = mid_y - ph * 0.5;
        let (pill_bg, pill_fg, pill_role) = if is_approval {
            (
                rgb_color(ISLAND_DARK.approval_pill, 255),
                rgb_tuple(ISLAND_DARK.approval_pill_text),
                TextRole::BodyBold,
            )
        } else if is_waiting {
            (
                rgb_color(ISLAND_WAITING_SHELL_BG, 255),
                rgb_tuple(ISLAND_WAITING_FG),
                TextRole::Body,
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
                view,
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
                view,
                pad_f + px * s,
                pad_f + py * s,
                pw * s,
                ph * s,
                (ph * 0.5) * s,
                pill_bg,
            );
        }
        push_centered_text(
            text_items,
            centered_mask,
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
    if !layout.display_title.is_empty() {
        let title_x = 51.0_f32;
        let title_w = (rx - title_x).max(24.0);
        text_items.push((
            fit_dp(&layout.display_title, title_w, 12.0),
            title_x,
            mid_y - 8.0,
            title_w,
            TextRole::BodyBold,
            12.0,
            text_rgb,
        ));
    }
}
