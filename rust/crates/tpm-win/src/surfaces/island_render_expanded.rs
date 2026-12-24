#![forbid(unsafe_code)]

//! Expanded Dynamic Island 2.0 renderer (`r = 20dp`, `12dp` outer pad, `8dp` row gap/radius).
//! Split from `island_render.rs` to keep every file well under `600 LOC`.

use std::collections::BTreeSet;

use tiny_skia::PixmapMut;
use tpm_core::metered::model_display::format_model_display_name;
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{island_max_rows, SemanticPalette, DARK_PALETTE};

use super::island_geom::{
    approval_bar_rect_dp, draw_island_brand_icon, expanded_row_height_dp, has_models_strip,
    island_clean_title, island_row_gap_dp, island_summary_pill, layout_model_slots_dp,
    localized_subagent_role, rgb_color, rgb_tuple, rgba_color, status_pill_label, ISLAND_DARK,
    ISLAND_ELAPSED_COL_W_DP, ISLAND_FOOTER_H_DP, ISLAND_HEADER_H_DP, ISLAND_MODELS_H_DP,
    ISLAND_PAD_DP, ISLAND_ROW_GAP_DP,
};
use super::island_render::{
    draw_delta_badge, draw_phase_indicator, format_elapsed, pill_border_color, push_centered_text,
    tone_colors, visible_rows_with_groups,
};
use super::{hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_dp, fit_label_text};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::icons::{draw_branch_rail, draw_chevron};
use crate::render::layout_kit::{draw_hairline, draw_resolved_icon_dp, phase_visual, IconRef};
use crate::render::menu_icons::{draw_menu_icon, MenuIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn render_island_expanded(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    centered_mask: &mut u64,
    row_hits: &mut Vec<(f64, f64, String)>,
    pin_hit: &mut (f64, f64, f64, f64),
    footer_hit: &mut Option<(f64, f64)>,
    state: &ViewState,
    renderer: &SharedRenderer,
    _pal: &SemanticPalette,
    _is_dark: bool,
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
    let pal = &DARK_PALETTE;
    let (text_rgb, muted_rgb) = (hex_rgb(pal.text), hex_rgb(pal.muted));
    let pad_dp = pad_f / s;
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
    let (pt_bg, pt_fg) = if pill_tone == "warning" {
        (
            rgb_color(ISLAND_DARK.approval_pill, 255),
            rgb_tuple(ISLAND_DARK.approval_pill_text),
        )
    } else {
        let (bg, fg) = tone_colors(pill_tone, pal);
        (hex_rgba(bg, 255), hex_rgb(fg))
    };
    let pill_role = if pill_tone == "warning" {
        TextRole::BodyBold
    } else {
        TextRole::Body
    };
    let sp_w = (estimate_text_width_dp(&pill_txt, 10.0) + 16.0).min(wf - 64.0);
    fill_rounded_rect(
        view,
        pad_f + outer_pad * s,
        pad_f + (cy_dp + 1.0) * s,
        sp_w * s,
        20.0 * s,
        10.0 * s,
        pt_bg,
    );
    push_centered_text(
        text_items,
        centered_mask,
        (
            fit_dp(&pill_txt, sp_w - 12.0, 10.0),
            outer_pad,
            cy_dp + 3.5,
            sp_w,
            pill_role,
            10.0,
            pt_fg,
        ),
    );
    draw_hairline(
        view,
        pad_dp + outer_pad,
        pad_dp + wf - outer_pad,
        pad_dp + cy_dp + ISLAND_HEADER_H_DP as f32 + 3.0,
        s,
        hex_rgba(pal.seam, 255),
    );
    cy_dp += ISLAND_HEADER_H_DP as f32 + ISLAND_ROW_GAP_DP as f32;

    let visible_rows = visible_rows_with_groups(&state.agents, collapsed);
    let shown_n = visible_rows.len().min(max_rows);
    for (idx, (row, parent_key)) in visible_rows.iter().take(max_rows).enumerate() {
        if idx > 0 {
            cy_dp += island_row_gap_dp(row.is_subagent) as f32;
        }
        let row_h_dp = expanded_row_height_dp(row.is_subagent) as f32;
        let x_off_dp = if row.is_subagent { 24.0 } else { outer_pad };
        let row_w_dp = wf - x_off_dp - outer_pad;
        let is_approval = row.phase == AgentPhase::WaitingApproval;
        let (row_bg, row_border) = if is_approval {
            (
                rgb_color(ISLAND_DARK.approval_row, 255),
                rgba_color(ISLAND_DARK.approval_border),
            )
        } else if row.is_subagent {
            (
                rgb_color(ISLAND_DARK.subagent_row, 255),
                rgba_color(ISLAND_DARK.subagent_border),
            )
        } else {
            (
                rgb_color(ISLAND_DARK.parent_row, 255),
                rgb_color(ISLAND_DARK.parent_border, 255),
            )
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
        stroke_rounded_rect(
            view,
            pad_f + x_off_dp * s,
            pad_f + cy_dp * s,
            row_w_dp * s,
            row_h_dp * s,
            8.0 * s,
            1.0,
            row_border,
        );
        if is_approval {
            let (bar_y, bar_h) = approval_bar_rect_dp(cy_dp, row_h_dp);
            fill_rounded_rect(
                view,
                pad_f + x_off_dp * s,
                pad_f + bar_y * s,
                3.0 * s,
                bar_h * s,
                1.5 * s,
                rgb_color(ISLAND_DARK.approval_bar, 255),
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
            pad_dp,
            x_off_dp + 21.0,
            r_mid - 7.0,
            14.0,
            s,
            true,
        );
        // Right-aligned slots: fixed 38dp elapsed col -> status pill (delta_x == 0) -> chevron -> Orca -> "N 子".
        let mut rx = wf - outer_pad - 6.0;
        let elapsed_txt = format_elapsed(row, tick_delta_secs);
        let elapsed_x = rx - ISLAND_ELAPSED_COL_W_DP;
        if !elapsed_txt.is_empty() {
            let (tx, tmw) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &elapsed_txt,
                TextRole::Numeric,
                10.0,
                ISLAND_ELAPSED_COL_W_DP,
                18.0,
                s,
                rx,
            );
            text_items.push((
                elapsed_txt,
                tx,
                r_mid - 6.5,
                tmw,
                TextRole::Numeric,
                10.0,
                muted_rgb,
            ));
        }
        rx = elapsed_x - 6.0;

        let st_lbl = status_pill_label(row);
        let pv = phase_visual(row.phase, pal);
        let st_w = estimate_text_width_dp(st_lbl, 10.0) + 12.0;
        let st_x = rx - st_w;
        let (st_bg, st_fg, st_role) = if is_approval {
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
            view,
            pad_f + st_x * s,
            pad_f + (r_mid - 8.5) * s,
            st_w * s,
            17.0 * s,
            8.5 * s,
            st_bg,
        );
        stroke_rounded_rect(
            view,
            pad_f + st_x * s,
            pad_f + (r_mid - 8.5) * s,
            st_w * s,
            17.0 * s,
            8.5 * s,
            1.0,
            pill_border_color(row.phase, pal, is_approval),
        );
        push_centered_text(
            text_items,
            centered_mask,
            (
                st_lbl.to_string(),
                st_x,
                r_mid - 6.5,
                st_w,
                st_role,
                10.0,
                st_fg,
            ),
        );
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
            let sw = estimate_text_width_dp(&sub_lbl, 10.0) + 10.0;
            let sx = rx - sw;
            fill_rounded_rect(
                view,
                pad_f + sx * s,
                pad_f + (r_mid - 8.0) * s,
                sw * s,
                16.0 * s,
                4.0 * s,
                rgb_color(ISLAND_DARK.subagent_tag, 255),
            );
            push_centered_text(
                text_items,
                centered_mask,
                (
                    sub_lbl,
                    sx,
                    r_mid - 6.5,
                    sw,
                    TextRole::Body,
                    10.0,
                    rgb_tuple(ISLAND_DARK.subagent_tag_text),
                ),
            );
            rx = sx - 4.0;
        }
        if row.is_orca {
            rx -= 14.0;
            draw_resolved_icon_dp(
                view,
                renderer.icons,
                IconRef::Brand("orca"),
                pad_dp + rx,
                pad_dp + r_mid - 5.5,
                11.0,
                s,
                true,
            );
            rx -= 4.0;
        }

        let mut title_x = x_off_dp + 39.0;
        if row.is_subagent && !row.subagent_kind.is_empty() {
            let role_zh = localized_subagent_role(&row.subagent_kind);
            let rw = estimate_text_width_dp(&role_zh, 10.0) + 10.0;
            fill_rounded_rect(
                view,
                pad_f + title_x * s,
                pad_f + (r_mid - 8.0) * s,
                rw * s,
                16.0 * s,
                4.0 * s,
                rgb_color(ISLAND_DARK.subagent_tag, 255),
            );
            push_centered_text(
                text_items,
                centered_mask,
                (
                    role_zh,
                    title_x,
                    r_mid - 6.5,
                    rw,
                    TextRole::Body,
                    10.0,
                    rgb_tuple(ISLAND_DARK.subagent_tag_text),
                ),
            );
            title_x += rw + 5.0;
        }
        let title_max_w = (rx - title_x).max(32.0);
        let (title_sz, title_role, title_y, title_rgb) = if row.is_subagent {
            (
                11.0,
                TextRole::Body,
                r_mid - 7.0,
                rgb_tuple(ISLAND_DARK.subagent_title),
            )
        } else {
            (12.0, TextRole::BodyBold, r_mid - 7.5, text_rgb)
        };
        text_items.push((
            fit_dp(&island_clean_title(&row.title), title_max_w, title_sz),
            title_x,
            title_y,
            title_max_w,
            title_role,
            title_sz,
            title_rgb,
        ));
        cy_dp += row_h_dp;
    }

    if has_models_strip(state, delta_tokens) {
        if shown_n > 0 {
            cy_dp += ISLAND_ROW_GAP_DP as f32;
        }
        let well_h = ISLAND_MODELS_H_DP as f32;
        let well_w = wf - outer_pad * 2.0;
        fill_rounded_rect(
            view,
            pad_f + outer_pad * s,
            pad_f + cy_dp * s,
            well_w * s,
            well_h * s,
            8.0 * s,
            rgb_color(ISLAND_DARK.model_well, 255),
        );
        stroke_rounded_rect(
            view,
            pad_f + outer_pad * s,
            pad_f + cy_dp * s,
            well_w * s,
            well_h * s,
            8.0 * s,
            1.0,
            rgb_color(ISLAND_DARK.model_well_border, 255),
        );
        let well_muted = rgb_tuple(ISLAND_DARK.model_well_muted);
        let m_mid = cy_dp + well_h * 0.5;
        let mut mx = outer_pad + 8.0;
        let mut m_right = wf - outer_pad - 8.0;
        if delta_tokens > 0 {
            let dw = draw_delta_badge(
                view,
                text_items,
                centered_mask,
                delta_tokens,
                delta_alpha,
                m_right,
                m_mid,
                pad_f,
                s,
            );
            m_right -= dw + 6.0;
        }
        if state.metered.live_tok_s > 0.0 {
            let rtxt = format!("{:.1} tok/s", state.metered.live_tok_s);
            let rw = estimate_text_width_dp(&rtxt, 10.0) + 4.0;
            m_right -= rw;
            text_items.push((
                rtxt,
                m_right,
                m_mid - 6.5,
                rw + 2.0,
                TextRole::Numeric,
                10.0,
                well_muted,
            ));
            m_right -= 8.0;
        }
        if let Some(m3) = state.m3.as_ref() {
            let models: Vec<_> = m3.metered_models.iter().take(3).collect();
            let mut labels = Vec::with_capacity(models.len());
            let mut desired = [0.0_f32; 3];
            let mut measured = [0.0_f32; 3];
            let dw = renderer.dwrite.as_ref();
            for (i, m) in models.iter().enumerate() {
                let raw_name = if m.model_key.is_empty() {
                    m.display_name.as_str()
                } else {
                    m.model_key.as_str()
                };
                let mlabel = sanitize_display_label(&format_model_display_name(raw_name));
                let tw = dw
                    .and_then(|d| {
                        d.measure_text_width_dp(&mlabel, TextRole::Body, 10.0, 200.0, 16.0, s)
                    })
                    .unwrap_or_else(|| estimate_text_width_dp(&mlabel, 10.0));
                measured[i] = tw;
                desired[i] = 15.0 + tw + 1.0;
                labels.push(mlabel);
            }
            let slots = layout_model_slots_dp(&desired[..models.len()], m_right - mx, 8.0);
            for (i, m) in models.iter().enumerate() {
                if slots[i] < 20.0 || mx + 18.0 > m_right {
                    break;
                }
                draw_island_brand_icon(
                    view,
                    renderer.icons,
                    &m.brand_id,
                    pad_dp,
                    mx,
                    m_mid - 6.0,
                    12.0,
                    s,
                    true,
                );
                let avail = (slots[i] - 15.0).min(m_right - mx - 15.0).max(16.0);
                let fitted = if measured[i] <= avail {
                    labels[i].clone()
                } else {
                    fit_label_text(&labels[i], avail, |cand| {
                        dw.and_then(|d| {
                            d.measure_text_width_dp(cand, TextRole::Body, 10.0, 200.0, 16.0, s)
                        })
                        .unwrap_or_else(|| estimate_text_width_dp(cand, 10.0))
                    })
                };
                text_items.push((
                    fitted,
                    mx + 15.0,
                    m_mid - 6.5,
                    avail,
                    TextRole::Body,
                    10.0,
                    well_muted,
                ));
                mx += slots[i] + 8.0;
            }
        }
        cy_dp += well_h;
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
            11.0,
            rgb_tuple(ISLAND_DARK.overflow_link),
        ));
    }
}
