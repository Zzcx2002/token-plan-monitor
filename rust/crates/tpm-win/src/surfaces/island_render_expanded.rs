#![forbid(unsafe_code)]

//! Expanded Dynamic Island 2.0 renderer (`r = 20dp`, `12dp` outer pad, `8dp` row gap/radius).
//! Split from `island_render.rs` to keep every file well under `600 LOC`.

use std::collections::BTreeSet;

use tiny_skia::PixmapMut;
use tpm_core::metered::model_display::format_model_display_name;
use tpm_core::presentation::brand::canonical_brand_icon_id;
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{island_max_rows, SemanticPalette};

use super::island_geom::{
    draw_island_brand_icon, expanded_row_height_dp, has_models_strip, island_clean_title,
    island_summary_pill, localized_subagent_role, status_pill_label, ISLAND_FOOTER_H_DP,
    ISLAND_HEADER_H_DP, ISLAND_MODELS_H_DP, ISLAND_PAD_DP, ISLAND_ROW_GAP_DP,
};
use super::island_render::{
    draw_delta_badge, draw_phase_indicator, format_elapsed, tone_colors, visible_rows_with_groups,
};
use super::{hex_rgb, hex_rgba, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp};
use crate::render::canvas::fill_rounded_rect;
use crate::render::icons::{draw_branch_rail, draw_chevron};
use crate::render::layout_kit::phase_visual;
use crate::render::menu_icons::{draw_menu_icon, MenuIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn render_island_expanded(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    row_hits: &mut Vec<(f64, f64, String)>,
    pin_hit: &mut (f64, f64, f64, f64),
    footer_hit: &mut Option<(f64, f64)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    wf: f32,
    pad_f: f32,
    s: f32,
    pinned: bool,
    pulse_phase: f32,
    pulse_running: bool,
    delta_tokens: u64,
    delta_alpha: f32,
    work_h_dp: f64,
    tick_delta_secs: u64,
    collapsed: &BTreeSet<String>,
) {
    let (text_rgb, muted_rgb, accent_rgb) =
        (hex_rgb(pal.text), hex_rgb(pal.muted), hex_rgb(pal.accent));
    let max_rows = island_max_rows(work_h_dp);
    let outer_pad = ISLAND_PAD_DP as f32;
    let mut cy_dp = outer_pad;
    let pin_x = wf - outer_pad - 20.0;
    *pin_hit = (
        pin_x as f64,
        cy_dp as f64,
        (wf - outer_pad) as f64,
        (cy_dp + ISLAND_HEADER_H_DP as f32) as f64,
    );
    if pinned {
        fill_rounded_rect(
            view,
            pad_f + pin_x * s,
            pad_f + (cy_dp + 1.0) * s,
            20.0 * s,
            20.0 * s,
            6.0 * s,
            hex_rgba(pal.accent, 52),
        );
    }
    draw_menu_icon(
        view,
        pad_f + (pin_x + 10.0) * s,
        pad_f + (cy_dp + 11.0) * s,
        12.0 * s,
        MenuIconKind::Pin,
        if pinned {
            hex_rgba(pal.accent, 255)
        } else {
            hex_rgba(pal.muted, 255)
        },
    );
    // Header summary pill computed strictly from `state.agents` (`island_rows`).
    let (pill_txt, pill_tone) = island_summary_pill(&state.agents);
    let (pt_bg, pt_fg) = tone_colors(pill_tone, pal);
    let sp_w = (estimate_text_width_dp(&pill_txt, 10.5) + 16.0).min(wf - 64.0);
    fill_rounded_rect(
        view,
        pad_f + outer_pad * s,
        pad_f + (cy_dp + 1.0) * s,
        sp_w * s,
        20.0 * s,
        10.0 * s,
        hex_rgba(pt_bg, 255),
    );
    text_items.push((
        fit_dp(&pill_txt, sp_w - 12.0, 10.5),
        outer_pad + 8.0,
        cy_dp + 3.5,
        (sp_w - 12.0).max(20.0),
        TextRole::BodyBold,
        10.5,
        hex_rgb(pt_fg),
    ));
    cy_dp += ISLAND_HEADER_H_DP as f32 + ISLAND_ROW_GAP_DP as f32;

    let visible_rows = visible_rows_with_groups(&state.agents, collapsed);
    let shown_n = visible_rows.len().min(max_rows);
    for (idx, (row, parent_key)) in visible_rows.iter().take(max_rows).enumerate() {
        if idx > 0 {
            cy_dp += ISLAND_ROW_GAP_DP as f32;
        }
        let row_h_dp = expanded_row_height_dp(row.is_subagent) as f32;
        let x_off_dp = if row.is_subagent { 24.0 } else { outer_pad };
        let row_w_dp = wf - x_off_dp - outer_pad;
        let is_approval = row.phase == AgentPhase::WaitingApproval;
        let row_bg = if is_approval {
            hex_rgba(pal.warning_surface, 255)
        } else if row.is_subagent {
            hex_rgba(pal.subagent_surface, 255)
        } else {
            hex_rgba(pal.hud_slot, 255)
        };
        if !row.is_subagent && row.subagent_count > 0 {
            row_hits.push((
                cy_dp as f64,
                (cy_dp + row_h_dp) as f64,
                parent_key.clone().unwrap_or_default(),
            ));
        }
        fill_rounded_rect(
            view,
            pad_f + x_off_dp * s,
            pad_f + cy_dp * s,
            row_w_dp * s,
            row_h_dp * s,
            8.0 * s,
            row_bg,
        );
        if is_approval {
            fill_rounded_rect(
                view,
                pad_f + x_off_dp * s,
                pad_f + (cy_dp + 3.0) * s,
                3.0 * s,
                (row_h_dp - 6.0) * s,
                1.5 * s,
                hex_rgba(pal.status_warning_dot, 255),
            );
        }
        if row.is_subagent {
            draw_branch_rail(
                view,
                pad_f + (outer_pad + 2.0) * s,
                pad_f + cy_dp * s,
                row_h_dp * s,
                s,
                row.is_last_child,
                hex_rgba(pal.subagent_rail, 255),
            );
        }
        let r_mid = cy_dp + row_h_dp * 0.5;
        draw_phase_indicator(
            view,
            row.phase,
            pulse_running,
            pulse_phase,
            x_off_dp + 11.0,
            r_mid,
            8.5,
            pad_f,
            s,
            row_bg,
            pal,
        );
        draw_island_brand_icon(
            view,
            renderer.icons,
            &row.brand_id,
            x_off_dp + 21.0,
            r_mid - 7.0,
            14.0,
            s,
            is_dark,
        );
        // Right-aligned slots: elapsed -> explicit Chinese status -> chevron -> Orca -> "N 子".
        let mut rx = wf - outer_pad - 6.0;
        let elapsed_txt = format_elapsed(row, tick_delta_secs);
        let elapsed_w = estimate_text_width_dp(&elapsed_txt, 10.0).clamp(26.0, 44.0);
        let elapsed_x = rx - elapsed_w;
        text_items.push((
            elapsed_txt,
            elapsed_x,
            r_mid - 6.5,
            elapsed_w + 2.0,
            TextRole::Numeric,
            10.0,
            muted_rgb,
        ));
        rx = elapsed_x - 6.0;

        let st_lbl = status_pill_label(row);
        let pv = phase_visual(row.phase, pal);
        let st_w = estimate_text_width_dp(st_lbl, 10.0) + 10.0;
        let st_x = rx - st_w;
        fill_rounded_rect(
            view,
            pad_f + st_x * s,
            pad_f + (r_mid - 8.5) * s,
            st_w * s,
            17.0 * s,
            8.5 * s,
            hex_rgba(pv.tint_hex, 255),
        );
        text_items.push((
            st_lbl.to_string(),
            st_x + 5.0,
            r_mid - 6.5,
            st_w - 6.0,
            TextRole::BodyBold,
            10.0,
            hex_rgb(pv.text_hex),
        ));
        rx = st_x - 5.0;

        let has_chev = !row.is_subagent && row.subagent_count > 0;
        if has_chev {
            rx -= 10.0;
            draw_chevron(
                view,
                pad_f + (rx + 4.0) * s,
                pad_f + r_mid * s,
                8.0 * s,
                !collapsed.contains(&row.title),
                hex_rgba(pal.muted, 255),
            );
            rx -= 4.0;
            let sub_lbl = format!("{} 子", row.subagent_count);
            let sw = estimate_text_width_dp(&sub_lbl, 9.5) + 10.0;
            let sx = rx - sw;
            fill_rounded_rect(
                view,
                pad_f + sx * s,
                pad_f + (r_mid - 8.0) * s,
                sw * s,
                16.0 * s,
                8.0 * s,
                hex_rgba(pal.subagent_surface, 255),
            );
            text_items.push((
                sub_lbl,
                sx + 5.0,
                r_mid - 6.0,
                sw - 6.0,
                TextRole::BodyBold,
                9.5,
                hex_rgb(pal.subagent),
            ));
            rx = sx - 4.0;
        }
        if row.is_orca {
            rx -= 14.0;
            if let Some(oid) = canonical_brand_icon_id("orca") {
                renderer.icons.draw_into(
                    view,
                    oid,
                    is_dark,
                    pad_f + rx * s,
                    pad_f + (r_mid - 5.5) * s,
                    11.0 * s,
                );
            }
            rx -= 4.0;
        }

        let mut title_x = x_off_dp + 39.0;
        if row.is_subagent && !row.subagent_kind.is_empty() {
            let role_zh = localized_subagent_role(&row.subagent_kind);
            let rw = estimate_text_width_dp(&role_zh, 9.5) + 10.0;
            fill_rounded_rect(
                view,
                pad_f + title_x * s,
                pad_f + (r_mid - 8.0) * s,
                rw * s,
                16.0 * s,
                8.0 * s,
                hex_rgba(pal.well_inset, 255),
            );
            text_items.push((
                role_zh,
                title_x + 5.0,
                r_mid - 6.0,
                rw - 6.0,
                TextRole::BodyBold,
                9.5,
                hex_rgb(pal.subagent),
            ));
            title_x += rw + 5.0;
        }
        let title_max_w = (rx - title_x).max(32.0);
        text_items.push((
            fit_dp(&island_clean_title(&row.title), title_max_w, 11.0),
            title_x,
            r_mid - 7.0,
            title_max_w,
            TextRole::BodyBold,
            11.0,
            if row.is_subagent {
                hex_rgb(pal.subagent)
            } else {
                text_rgb
            },
        ));
        cy_dp += row_h_dp;
    }

    if has_models_strip(state, delta_tokens) {
        if shown_n > 0 {
            cy_dp += ISLAND_ROW_GAP_DP as f32;
        }
        let m_mid = cy_dp + ISLAND_MODELS_H_DP as f32 * 0.5;
        let mut mx = outer_pad;
        let mut m_right = wf - outer_pad;
        if delta_tokens > 0 {
            let dw = draw_delta_badge(
                view,
                text_items,
                delta_tokens,
                delta_alpha,
                m_right,
                m_mid,
                pad_f,
                s,
                pal,
            );
            m_right -= dw + 6.0;
        }
        if state.metered.live_tok_s > 0.0 {
            let rtxt = format!("{:.1} tok/s", state.metered.live_tok_s);
            let rw = estimate_text_width_dp(&rtxt, 9.5) + 4.0;
            m_right -= rw;
            text_items.push((
                rtxt,
                m_right,
                m_mid - 6.0,
                rw + 2.0,
                TextRole::Numeric,
                9.5,
                muted_rgb,
            ));
            m_right -= 6.0;
        }
        if let Some(m3) = state.m3.as_ref() {
            let count = m3.metered_models.len().min(3);
            let slot_w = if count > 0 {
                ((m_right - mx) / count as f32).max(48.0)
            } else {
                0.0
            };
            for m in m3.metered_models.iter().take(3) {
                if mx + 24.0 > m_right {
                    break;
                }
                draw_island_brand_icon(
                    view,
                    renderer.icons,
                    &m.brand_id,
                    mx,
                    m_mid - 6.0,
                    12.0,
                    s,
                    is_dark,
                );
                let raw_name = if m.model_key.is_empty() {
                    m.display_name.as_str()
                } else {
                    m.model_key.as_str()
                };
                let mlabel = sanitize_display_label(&format_model_display_name(raw_name));
                let avail = (slot_w - 18.0).min(m_right - mx - 16.0).max(20.0);
                text_items.push((
                    fit_dp(&mlabel, avail, 9.5),
                    mx + 15.0,
                    m_mid - 6.0,
                    avail,
                    TextRole::Body,
                    9.5,
                    muted_rgb,
                ));
                mx += slot_w;
            }
        }
        cy_dp += ISLAND_MODELS_H_DP as f32;
    }

    let extra_overflow = state.agent_overflow + visible_rows.len().saturating_sub(max_rows);
    if extra_overflow > 0 {
        cy_dp += 6.0;
        *footer_hit = Some((cy_dp as f64, (cy_dp + ISLAND_FOOTER_H_DP as f32) as f64));
        text_items.push((
            format!("另有 {extra_overflow} 个会话 · 查看全部"),
            outer_pad,
            cy_dp + 3.0,
            wf - outer_pad * 2.0,
            TextRole::Body,
            10.5,
            accent_rgb,
        ));
    }
}
