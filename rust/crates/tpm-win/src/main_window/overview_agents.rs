#![forbid(unsafe_code)]

//! Agent session panel for Tab 1 (`概览`) extracted to keep `tab_overview.rs <= 450 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_seam, estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::{draw_brand_icon, OverviewTabState};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{draw_card, hex_color};
use crate::render::icons::{draw_branch_rail, draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, ViewState};
use crate::state_m3::{POPUP_MAX_DEFAULT_GROUPS, POPUP_MAX_DEFAULT_SUBAGENTS};
use crate::win32_sys::dwrite::TextRole;

#[allow(clippy::too_many_arguments)]
pub(super) fn render_agent_panel(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    state: &ViewState,
    ov: &OverviewTabState,
    icons: &BrandIconPool,
    origin_x: f32,
    y: f32,
    content_w: f32,
    viewport_bottom: f32,
    scale: f32,
    palette: &SemanticPalette,
) -> f32 {
    let Some(m3) = state.m3.as_ref() else {
        return 0.0;
    };
    let is_dark = state.effective_is_dark();
    let total_groups = m3.agent_groups.len();
    let shown_groups = if ov.agents_expand_all {
        total_groups
    } else {
        total_groups.min(POPUP_MAX_DEFAULT_GROUPS)
    };
    let parent_wrap = content_w < 380.0;
    let sub_wrap = content_w < 360.0;

    let mut panel_h = 38.0_f32;
    for grp in m3.agent_groups.iter().take(shown_groups) {
        panel_h += if parent_wrap { 46.0 } else { 32.0 };
        let sub_total = grp.subagents.len();
        let sub_shown = if ov.expanded_subagents.contains(&grp.id) {
            sub_total
        } else {
            sub_total.min(POPUP_MAX_DEFAULT_SUBAGENTS)
        };
        panel_h += sub_shown as f32 * if sub_wrap { 38.0 } else { 26.0 };
        if sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
            panel_h += 24.0;
        }
    }
    if total_groups > POPUP_MAX_DEFAULT_GROUPS {
        panel_h += 28.0;
    }
    if total_groups == 0 {
        panel_h += 32.0;
    }

    if y > viewport_bottom {
        return panel_h;
    }
    draw_card(
        pm,
        origin_x * scale,
        y * scale,
        content_w * scale,
        panel_h * scale,
        14.0 * scale,
        hex_color(palette.card, 255),
        hex_color(palette.border, 255),
    );
    push_text(
        texts,
        format!("Agent 会话 ({total_groups})"),
        origin_x + 14.0,
        y + 10.0,
        180.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let mut ay = y + 34.0;
    draw_seam(
        pm,
        origin_x + 12.0,
        ay - 2.0,
        content_w - 24.0,
        scale,
        palette,
    );

    if total_groups == 0 {
        push_text(
            texts,
            "当前无活跃 Agent 会话",
            origin_x + 14.0,
            ay + 6.0,
            content_w - 28.0,
            18.0,
            TextRole::Body,
            12.0,
            palette.muted,
        );
    }

    for grp in m3.agent_groups.iter().take(shown_groups) {
        let row_h = if parent_wrap { 46.0 } else { 32.0 };
        let sub_total = grp.subagents.len();
        let is_sub_exp = ov.expanded_subagents.contains(&grp.id);
        let sub_shown = if is_sub_exp {
            sub_total
        } else {
            sub_total.min(POPUP_MAX_DEFAULT_SUBAGENTS)
        };
        let sub_h = if sub_wrap { 38.0 } else { 26.0 };
        let group_h = row_h
            + sub_shown as f32 * sub_h
            + if sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
                24.0
            } else {
                0.0
            };
        if ay > viewport_bottom + 16.0 || ay + group_h < 20.0 {
            ay += group_h;
            continue;
        }
        if ay + row_h >= 20.0 && ay <= viewport_bottom + 16.0 {
            let (dot_hex, text_hex) = phase_dot_text(palette, grp.parent.phase);
            // Static blue-gray hollow ring for `waiting`, zero pulse.
            draw_phase_icon(
                pm,
                (origin_x + 18.0) * scale,
                (ay + 15.0) * scale,
                10.0 * scale,
                phase_icon_kind(grp.parent.phase),
                hex_color(dot_hex, 255),
                hex_color(palette.card, 255),
            );
            draw_brand_icon(
                pm,
                icons,
                &grp.parent.brand_id,
                origin_x + 30.0,
                ay + 8.0,
                15.0,
                scale,
                is_dark,
            );
            let status_txt = grp.display_status();
            let title_max = if parent_wrap {
                content_w - 64.0
            } else {
                (content_w - 176.0).max(80.0)
            };
            push_text(
                texts,
                fit_dp(&grp.parent.title, title_max, 12.0),
                origin_x + 50.0,
                ay + 7.0,
                title_max,
                18.0,
                TextRole::BodyBold,
                12.0,
                palette.text,
            );
            if parent_wrap {
                push_text(
                    texts,
                    fit_dp(&status_txt, content_w - 64.0, 11.0),
                    origin_x + 50.0,
                    ay + 25.0,
                    content_w - 64.0,
                    16.0,
                    TextRole::Body,
                    11.0,
                    text_hex,
                );
            } else {
                let sw = estimate_text_width_dp(&status_txt, 11.0);
                push_text(
                    texts,
                    fit_dp(&status_txt, 112.0, 11.0),
                    origin_x + content_w - 14.0 - sw.min(112.0),
                    ay + 8.0,
                    112.0,
                    16.0,
                    TextRole::Body,
                    11.0,
                    text_hex,
                );
            }
        }
        ay += row_h;

        for (si, sub) in grp.subagents.iter().take(sub_shown).enumerate() {
            let sh = sub_h;
            if ay > viewport_bottom + 16.0 || ay + sh < 20.0 {
                ay += sh;
                continue;
            }
            let is_last = si + 1 == sub_shown && sub_total <= POPUP_MAX_DEFAULT_SUBAGENTS;
            draw_branch_rail(
                pm,
                (origin_x + 22.0) * scale,
                ay * scale,
                sh * scale,
                scale,
                is_last,
                hex_color(palette.subagent_rail, 255),
            );
            let (sdot_hex, stext_hex) = phase_dot_text(palette, sub.phase);
            draw_phase_icon(
                pm,
                (origin_x + 48.0) * scale,
                (ay + 13.0) * scale,
                8.5 * scale,
                phase_icon_kind(sub.phase),
                hex_color(sdot_hex, 255),
                hex_color(palette.card, 255),
            );
            draw_brand_icon(
                pm,
                icons,
                &sub.brand_id,
                origin_x + 58.0,
                ay + 6.0,
                14.0,
                scale,
                is_dark,
            );
            let mut sx = origin_x + 76.0;
            if !sub.subagent_kind.is_empty() {
                let role_w =
                    (estimate_text_width_dp(&sub.subagent_kind, 9.5) + 8.0).clamp(28.0, 64.0);
                crate::render::canvas::fill_rounded_rect(
                    pm,
                    sx * scale,
                    (ay + 6.0) * scale,
                    role_w * scale,
                    14.0 * scale,
                    4.0 * scale,
                    hex_color(palette.subagent_surface, 255),
                );
                push_text(
                    texts,
                    fit_dp(&sub.subagent_kind, role_w - 6.0, 9.5),
                    sx + 4.0,
                    ay + 6.5,
                    role_w - 6.0,
                    13.0,
                    TextRole::BodyBold,
                    9.5,
                    palette.subagent,
                );
                sx += role_w + 5.0;
            }
            let right_reserve = if sub_wrap { 12.0 } else { 56.0 };
            let smax = (origin_x + content_w - sx - right_reserve).max(40.0);
            push_text(
                texts,
                fit_dp(&sub.title, smax, 11.5),
                sx,
                ay + 5.0,
                smax,
                16.0,
                TextRole::Body,
                11.5,
                palette.text_secondary,
            );
            if sub_wrap {
                push_text(
                    texts,
                    &sub.status_text,
                    origin_x + 76.0,
                    ay + 20.0,
                    content_w - 88.0,
                    14.0,
                    TextRole::Body,
                    10.5,
                    stext_hex,
                );
            } else {
                let ew = estimate_text_width_dp(&sub.elapsed_label, 10.5);
                push_text(
                    texts,
                    &sub.elapsed_label,
                    origin_x + content_w - 14.0 - ew,
                    ay + 6.0,
                    ew + 6.0,
                    14.0,
                    TextRole::Numeric,
                    10.5,
                    palette.muted,
                );
            }
            ay += sh;
        }
        if sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
            if ay <= viewport_bottom + 16.0 && ay + 24.0 >= 20.0 {
                let rem = sub_total - POPUP_MAX_DEFAULT_SUBAGENTS;
                let lbl = if is_sub_exp {
                    "收起子代理".to_string()
                } else {
                    format!("展开其余 {rem} 个子代理")
                };
                crate::render::icons::draw_chevron_vertical(
                    pm,
                    (origin_x + 40.0) * scale,
                    (ay + 12.0) * scale,
                    9.0 * scale,
                    is_sub_exp,
                    hex_color(palette.accent, 255),
                );
                push_text(
                    texts,
                    lbl,
                    origin_x + 48.0,
                    ay + 4.0,
                    content_w - 64.0,
                    16.0,
                    TextRole::BodyBold,
                    11.5,
                    palette.accent,
                );
                hits.push(HitRegion {
                    x: origin_x + 42.0,
                    y: ay,
                    w: content_w - 56.0,
                    h: 22.0,
                    action: HitAction::ToggleSubagentExpand(grp.id.clone()),
                    tooltip: None,
                });
            }
            ay += 24.0;
        }
    }
    if total_groups > POPUP_MAX_DEFAULT_GROUPS {
        let rem = total_groups - POPUP_MAX_DEFAULT_GROUPS;
        let lbl = if ov.agents_expand_all {
            "收起".to_string()
        } else {
            format!("展开全部 (+{rem})")
        };
        let tw = estimate_text_width_dp(&lbl, 12.0);
        push_text(
            texts,
            lbl,
            origin_x + (content_w - tw) * 0.5,
            ay + 5.0,
            tw + 16.0,
            18.0,
            TextRole::BodyBold,
            12.0,
            palette.accent,
        );
        hits.push(HitRegion {
            x: origin_x + 12.0,
            y: ay,
            w: content_w - 24.0,
            h: 24.0,
            action: HitAction::ToggleAgentExpandAll,
            tooltip: None,
        });
    }
    panel_h + 12.0
}

fn phase_dot_text(palette: &SemanticPalette, phase: AgentPhase) -> (&'static str, &'static str) {
    match phase {
        AgentPhase::Running => (palette.status_info_dot, palette.status_info_text),
        AgentPhase::WaitingApproval => (palette.status_warning_dot, palette.status_warning_text),
        AgentPhase::Waiting => (palette.status_waiting_dot, palette.status_waiting_text),
        AgentPhase::Completed => (palette.status_ok_dot, palette.status_ok_text),
        AgentPhase::Idle => (palette.status_muted_dot, palette.status_muted_text),
        AgentPhase::Error => (palette.status_error_dot, palette.status_error_text),
    }
}

fn phase_icon_kind(phase: AgentPhase) -> PhaseIconKind {
    match phase {
        AgentPhase::Running => PhaseIconKind::Running,
        AgentPhase::WaitingApproval => PhaseIconKind::WaitingApproval,
        AgentPhase::Waiting => PhaseIconKind::Waiting,
        AgentPhase::Completed => PhaseIconKind::Completed,
        AgentPhase::Idle => PhaseIconKind::Idle,
        AgentPhase::Error => PhaseIconKind::Error,
    }
}
