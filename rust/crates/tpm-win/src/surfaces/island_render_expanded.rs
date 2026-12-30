#![forbid(unsafe_code)]

//! Expanded Dynamic Island 2.0 renderer (`r = 20dp`, `12dp` outer pad, `8dp` row gap/radius).
//! Split from `island_render.rs` to keep every file well under `600 LOC`.

#[path = "island_token_strip.rs"]
mod island_token_strip;

use std::collections::BTreeSet;

use tiny_skia::PixmapMut;
use tpm_core::metered::model_display::format_model_display_name;
use tpm_core::presentation::labels::sanitize_display_label;
use tpm_core::presentation::{island_max_rows, SemanticPalette, DARK_PALETTE};

use super::island_geom::{
    approval_bar_rect_dp, draw_island_brand_icon, expanded_row_height_dp, island_row_gap_dp,
    layout_model_slots_dp, rgb_color, rgb_tuple, rgba_color, ISLAND_DARK, ISLAND_FOOTER_H_DP,
    ISLAND_PAD_DP, ISLAND_ROW_GAP_DP, ISLAND_SOFT,
};
use super::island_render::{
    draw_delta_badge, format_elapsed, push_centered_text, visible_rows_with_groups_keyed,
};
use super::island_snap::{format_cache_hit_label as fmt_cache_hit, has_models_row};
use super::island_title::{
    island_display_title, island_has_brand_png, IslandTitleSurface, ISLAND_WAITING_FG,
    ISLAND_WAITING_ROW_BG,
};
use super::{hex_rgb, hex_rgba, trailing_text_x, SharedRenderer, TextRow};
use crate::main_window::controls::{estimate_text_width_dp, fit_label_text};
use crate::render::agent_row_grid::{IslandRowCols, ELAPSED_COL_W_DP, ISLAND_STATUS_W_DP};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::fill_h_grad_rrect;
use crate::render::icons::{draw_chevron, stroke_line};
use crate::render::layout_kit::{
    display_role_badge_zh, phase_short_pill_label, phase_visual, push_u64_dec, role_badge_width_dp,
    ELAPSED_PLACEHOLDER, ISLAND_PLACEHOLDER_RGB,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[cfg(test)]
pub(super) use self::island_token_strip::{draw_token_strip_row1, token_strip_height_dp};
#[cfg(test)]
pub(super) use super::island_snap::format_cache_hit_label;

pub(super) fn expanded_token_strip_height_dp(state: &ViewState, delta_tokens: u64) -> f64 {
    island_token_strip::token_strip_height_dp(state, has_models_row(state, delta_tokens))
}

pub(super) fn fit_island_title(
    dw: Option<&crate::win32_sys::dwrite::DWriteEngine>,
    raw_title: &str,
    max_w: f32,
    role: TextRole,
    font_sz: f32,
    scale: f32,
) -> String {
    let budget = (max_w - 1.0).max(0.0);
    fit_label_text(raw_title, budget, &|cand| {
        dw.and_then(|d| d.measure_text_width_dp(cand, role, font_sz, 400.0, 18.0, scale))
            .unwrap_or_else(|| estimate_text_width_dp(cand, font_sz))
    })
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(in crate::surfaces) fn render_island_expanded(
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
    _pulse_phase: f32,
    _pulse_running: bool,
    delta_tokens: u64,
    delta_alpha: f32,
    work_h_dp: f64,
    tick_delta_secs: u64,
    collapsed: &BTreeSet<String>,
    reduce_motion: bool,
    snapshot_mode: bool,
    mut phase_slots_out: Option<
        &mut crate::render::agent_phase_anim::PhaseSlotList<
            { crate::render::agent_phase_anim::MAX_ISLAND_PHASE_SLOTS },
        >,
    >,
    surf_px: [u32; 2],
) {
    let pal = &DARK_PALETTE;
    let (text_rgb, muted_rgb) = (hex_rgb(pal.text), hex_rgb(pal.muted));
    let pad_dp = pad_f / s;
    let max_rows = island_max_rows(work_h_dp);
    let outer_pad = ISLAND_PAD_DP as f32;
    let mut non_centered: Vec<TextRow> = Vec::with_capacity(64);
    let mut cy_dp = super::island::draw_expanded_header(
        view,
        text_items,
        centered_mask,
        pin_hit,
        state,
        pal,
        wf,
        pad_f,
        pad_dp,
        s,
        pinned,
        true,
    );

    let group_keys = state
        .m3
        .as_ref()
        .map(|m| m.island_group_keys.as_slice())
        .unwrap_or(&[]);
    let visible_rows = visible_rows_with_groups_keyed(&state.agents, group_keys, collapsed);
    let shown_n = visible_rows.len().min(max_rows);
    for (idx, (row, parent_key, is_orphan)) in visible_rows.iter().take(max_rows).enumerate() {
        let is_nested_sub = row.is_subagent && !*is_orphan;
        if idx > 0 {
            cy_dp += island_row_gap_dp(is_nested_sub) as f32;
        }
        let row_h_dp = expanded_row_height_dp(is_nested_sub) as f32;
        let cols = IslandRowCols::compute(wf, outer_pad, is_nested_sub);
        let is_approval = row.phase == AgentPhase::WaitingApproval;
        let row_rgb = if is_nested_sub {
            ISLAND_SOFT.child_row
        } else {
            ISLAND_SOFT.parent_row
        };
        let row_bg = rgb_color(row_rgb, 255);
        if !row.is_subagent && row.subagent_count > 0 {
            row_hits.push((
                cy_dp as f64,
                (cy_dp + row_h_dp) as f64,
                parent_key.clone().unwrap_or_default(),
            ));
        }
        let (rx0, ry0, rw, rh, rad) = (
            pad_f + cols.row_x * s,
            pad_f + cy_dp * s,
            (wf - outer_pad * 2.0) * s,
            row_h_dp * s,
            8.0 * s,
        );
        fill_rounded_rect(view, rx0, ry0, rw, rh, rad, row_bg);
        if is_approval {
            fill_h_grad_rrect(
                view,
                [rx0, ry0, rw, rh, rad],
                rgba_color(ISLAND_SOFT.approval_wash_left),
                rgba_color(ISLAND_SOFT.approval_wash_right),
            );
            let (bar_y, bar_h) = approval_bar_rect_dp(cy_dp, row_h_dp);
            fill_rounded_rect(
                view,
                rx0,
                pad_f + bar_y * s,
                3.0 * s,
                bar_h * s,
                1.5 * s,
                rgb_color(ISLAND_SOFT.approval_bar, 255),
            );
        }
        let r_mid = cy_dp + row_h_dp * 0.5;
        super::island_pulse_dirty::draw_expanded_phase_and_record(
            view,
            row.phase,
            cols.phase_cx,
            r_mid,
            pad_f,
            pad_dp,
            s,
            row_rgb,
            rx0,
            ry0,
            rw,
            rh,
            cols.brand_x,
            is_approval,
            pal,
            reduce_motion,
            snapshot_mode,
            phase_slots_out.as_deref_mut(),
            surf_px,
        );
        // Col 2: Fixed 16x16dp brand icon aligned vertically across ALL rows.
        draw_island_brand_icon(
            view,
            renderer.icons,
            &row.brand_id,
            pad_dp,
            cols.brand_x,
            r_mid - 8.0,
            16.0,
            s,
            true,
        );
        // Col 5: Fixed 42.0dp right-aligned elapsed or muted `—` placeholder.
        let elapsed_txt = format_elapsed(row, tick_delta_secs);
        let (disp_time, time_rgb) = if elapsed_txt.is_empty() {
            (ELAPSED_PLACEHOLDER, ISLAND_PLACEHOLDER_RGB)
        } else {
            (elapsed_txt.as_str(), muted_rgb)
        };
        let (tx, tmw) = trailing_text_x(
            renderer.dwrite.as_ref(),
            disp_time,
            TextRole::Numeric,
            10.0,
            ELAPSED_COL_W_DP,
            18.0,
            s,
            cols.time_right_x,
        );
        non_centered.push((
            disp_time.to_string(),
            tx,
            r_mid - 6.5,
            tmw,
            TextRole::Numeric,
            10.0,
            time_rgb,
        ));
        // Col 4: Fixed 52.0dp borderless tonal status pill (18dp high, aligned across ALL rows).
        let st_lbl = phase_short_pill_label(row.phase);
        let pv = phase_visual(row.phase, pal);
        let (st_bg, st_fg, st_role) = if is_approval {
            (
                rgb_color(ISLAND_DARK.approval_pill, 255),
                rgb_tuple(ISLAND_DARK.approval_pill_text),
                TextRole::BodyBold,
            )
        } else if matches!(row.phase, AgentPhase::Waiting | AgentPhase::Idle) {
            (
                rgb_color(ISLAND_WAITING_ROW_BG, 255),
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
        fill_rounded_rect(
            view,
            pad_f + cols.status_x * s,
            pad_f + (r_mid - 9.0) * s,
            ISLAND_STATUS_W_DP * s,
            18.0 * s,
            9.0 * s,
            st_bg,
        );
        push_centered_text(
            text_items,
            centered_mask,
            (
                st_lbl.to_string(),
                cols.status_x,
                r_mid - 6.5,
                ISLAND_STATUS_W_DP,
                st_role,
                10.0,
                st_fg,
            ),
        );
        // Col 3: Optional L-rail strictly inside Col 3 (never shifts brand icon).
        if let Some(rail_x) = cols.rail_x {
            let rx_l = pad_f + (rail_x + 3.0) * s;
            let ry_top = pad_f + (cy_dp - 4.0) * s;
            let ry_mid = pad_f + r_mid * s;
            let r_col = hex_rgba(pal.subagent_rail, 255);
            let continues = !row.is_last_child
                && idx + 1 < shown_n
                && visible_rows
                    .get(idx + 1)
                    .is_some_and(|(nr, nk, no)| nr.is_subagent && !*no && nk == parent_key);
            let ry_bot = if continues {
                pad_f + (cy_dp + row_h_dp) * s
            } else {
                ry_mid
            };
            stroke_line(view, &[(rx_l, ry_top), (rx_l, ry_bot)], 1.2 * s, r_col);
            stroke_line(
                view,
                &[(rx_l, ry_mid), (pad_f + (rail_x + 10.0) * s, ry_mid)],
                1.2 * s,
                r_col,
            );
        }
        let mut rx = cols.col3_right_x;
        let has_chev = !row.is_subagent && row.subagent_count > 0;
        if has_chev {
            rx -= 10.0;
            draw_chevron(
                view,
                pad_f + (rx + 4.0) * s,
                pad_f + r_mid * s,
                8.0 * s,
                parent_key.as_deref().is_none_or(|k| !collapsed.contains(k)),
                hex_rgba(pal.muted, 255),
            );
            rx -= 4.0;
            let mut sub_lbl = String::with_capacity(8);
            crate::render::layout_kit::push_u64_dec(&mut sub_lbl, row.subagent_count as u64);
            sub_lbl.push_str(" 子");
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
        let rx = island_token_strip::draw_island_inline_badges(
            view,
            &mut non_centered,
            renderer.icons,
            row,
            cols.col3_x,
            rx,
            r_mid,
            pad_f,
            pad_dp,
            s,
        );
        let mut title_x = cols.col3_x;
        if row.is_subagent {
            let role_zh = display_role_badge_zh(&row.subagent_kind, row.is_orca);
            let rw = role_badge_width_dp(&role_zh);
            fill_rounded_rect(
                view,
                pad_f + title_x * s,
                pad_f + (r_mid - 9.0) * s,
                rw * s,
                18.0 * s,
                5.0 * s,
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
            title_x += rw + 6.0;
        }
        let title_max_w = (rx - title_x).max(28.0);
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
        let raw_title = island_display_title(
            row,
            IslandTitleSurface::Expanded,
            island_has_brand_png(&row.brand_id, renderer.icons),
        );
        if !raw_title.is_empty() {
            non_centered.push((
                fit_island_title(
                    renderer.dwrite.as_ref(),
                    &raw_title,
                    title_max_w,
                    title_role,
                    title_sz,
                    s,
                ),
                title_x,
                title_y,
                title_max_w,
                title_role,
                title_sz,
                title_rgb,
            ));
        }
        cy_dp += row_h_dp;
    }

    let has_r2 = has_models_row(state, delta_tokens);
    let strip_h = island_token_strip::token_strip_height_dp(state, has_r2) as f32;
    if strip_h > 0.0 {
        if shown_n > 0 {
            cy_dp += ISLAND_ROW_GAP_DP as f32;
        }
        let well_w = wf - outer_pad * 2.0;
        fill_rounded_rect(
            view,
            pad_f + outer_pad * s,
            pad_f + cy_dp * s,
            well_w * s,
            strip_h * s,
            8.0 * s,
            rgb_color(ISLAND_SOFT.token_well, 255),
        );
        stroke_rounded_rect(
            view,
            pad_f + outer_pad * s,
            pad_f + cy_dp * s,
            well_w * s,
            strip_h * s,
            8.0 * s,
            1.0,
            rgba_color(ISLAND_SOFT.token_well_border),
        );
        let m_mid = island_token_strip::draw_token_strip_row1(
            view,
            &mut non_centered,
            renderer.dwrite.as_ref(),
            state,
            [outer_pad + 8.0, cy_dp, well_w - 16.0, pad_f, s],
            has_r2,
        );
        if has_r2 {
            let well_muted = rgb_tuple(ISLAND_DARK.model_well_muted);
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
            let mut models = [None; 3];
            let mut labels: [String; 3] = [String::new(), String::new(), String::new()];
            let mut desired = [0.0_f32; 3];
            let mut measured = [0.0_f32; 3];
            let mut count = 0usize;
            let dw = renderer.dwrite.as_ref();
            if let Some(m3) = state.m3.as_ref() {
                for (i, m) in m3.metered_models.iter().take(3).enumerate() {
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
                    labels[i] = mlabel;
                    models[i] = Some(m);
                    count += 1;
                }
            }
            if state.metered.live_tok_s > 0.0 {
                let rtxt = format!("{:.1} tok/s", state.metered.live_tok_s);
                let rw = estimate_text_width_dp(&rtxt, 10.0) + 4.0;
                m_right -= rw;
                non_centered.push((
                    rtxt,
                    m_right,
                    m_mid - 6.5,
                    rw + 2.0,
                    TextRole::Numeric,
                    10.0,
                    well_muted,
                ));
                m_right -= 8.0;
            } else if let Some(hit_lbl) = fmt_cache_hit(state.metered.today_dims) {
                let rw = estimate_text_width_dp(&hit_lbl, 10.0) + 4.0;
                let models_need: f32 =
                    desired[..count].iter().sum::<f32>() + count.saturating_sub(1) as f32 * 8.0;
                if count == 0 || models_need + rw + 8.0 <= (m_right - mx) {
                    m_right -= rw;
                    non_centered.push((
                        hit_lbl,
                        m_right,
                        m_mid - 6.5,
                        rw + 2.0,
                        TextRole::Numeric,
                        10.0,
                        well_muted,
                    ));
                    m_right -= 8.0;
                }
            }
            let slots = layout_model_slots_dp(&desired[..count], m_right - mx, 8.0);
            for i in 0..count {
                let Some(m) = models[i] else { break };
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
                    fit_label_text(&labels[i], avail, &|cand| {
                        dw.and_then(|d| {
                            d.measure_text_width_dp(cand, TextRole::Body, 10.0, 200.0, 16.0, s)
                        })
                        .unwrap_or_else(|| estimate_text_width_dp(cand, 10.0))
                    })
                };
                non_centered.push((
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
        cy_dp += strip_h;
    }

    let extra_overflow = state.agent_overflow + visible_rows.len().saturating_sub(max_rows);
    if extra_overflow > 0 {
        cy_dp += 6.0;
        *footer_hit = Some((cy_dp as f64, (cy_dp + ISLAND_FOOTER_H_DP as f32) as f64));
        let mut ov_txt = String::with_capacity(28);
        ov_txt.push_str("另有 ");
        push_u64_dec(&mut ov_txt, extra_overflow as u64);
        ov_txt.push_str(" 个会话 · 查看全部");
        non_centered.push((
            ov_txt,
            outer_pad,
            cy_dp + 3.0,
            wf - outer_pad * 2.0,
            TextRole::Body,
            11.0,
            rgb_tuple(ISLAND_DARK.overflow_link),
        ));
    }
    text_items.extend(non_centered);
}
