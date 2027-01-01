#![forbid(unsafe_code)]

//! Agent session panel for Tab 1 (`概览`) aligned with Python `00af3ac` & UI contract `v1.5-frozen` §4.
//! Row renderers live in `overview_agents_rows.rs` to keep every file strictly `<= 600 LOC`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    draw_action_button, draw_inset_group_card, draw_seam, estimate_text_width_dp, fit_dp,
    push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::overview_agents_rows::{
    compute_parent_badge_col_x, draw_pill, render_child_row, render_orphan_row, render_parent_row,
};
use crate::main_window::tab_overview::OverviewTabState;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::hex_color;
use crate::state::{AgentPhase, ViewState};
use crate::state_m3::{M3ViewData, POPUP_MAX_DEFAULT_GROUPS, POPUP_MAX_DEFAULT_SUBAGENTS};
use crate::win32_sys::dwrite::TextRole;

const PARENT_ROW_H_DP: f32 = 32.0;
const ORPHAN_ROW_H_DP: f32 = 32.0;
const CHILD_ROW_H_DP: f32 = 26.0;

#[allow(clippy::too_many_arguments)]
#[inline(never)]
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
    body_y: f32,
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
    let narrow_parent = content_w < 430.0;

    let mut panel_h = 50.0_f32;
    for grp in m3.agent_groups.iter().take(shown_groups) {
        if grp.is_orphan {
            panel_h += grp.subagents.len().max(1) as f32 * ORPHAN_ROW_H_DP;
            continue;
        }
        let is_collapsed = ov.collapsed_groups.contains(&grp.id);
        panel_h += PARENT_ROW_H_DP;
        if !is_collapsed {
            let sub_total = grp.subagents.len();
            let sub_shown = if ov.expanded_subagents.contains(&grp.id) {
                sub_total
            } else {
                sub_total.min(POPUP_MAX_DEFAULT_SUBAGENTS)
            };
            panel_h += sub_shown as f32 * CHILD_ROW_H_DP;
            if sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
                panel_h += 24.0;
            }
        }
    }
    if total_groups > POPUP_MAX_DEFAULT_GROUPS {
        panel_h += 28.0;
    }
    if total_groups == 0 {
        panel_h += 32.0;
    }

    if y + 38.0 > viewport_bottom || y + panel_h < body_y - 1.0 {
        return panel_h + 12.0;
    }
    draw_inset_group_card(pm, origin_x, y, content_w, panel_h, scale, palette);
    crate::render::agent_phase_anim::set_main_panel_grad(
        crate::render::agent_phase_anim::MainPanelGrad {
            top_rgb: crate::surfaces::hex_rgb(palette.card_top).into(),
            bot_rgb: crate::surfaces::hex_rgb(palette.card_bottom).into(),
            y0_px: (y * scale + 0.5)
                .round()
                .clamp(i16::MIN as f32, i16::MAX as f32) as i16,
            y1_px: ((y + panel_h) * scale - 0.5)
                .round()
                .clamp(i16::MIN as f32, i16::MAX as f32) as i16,
            vp_top_px: (body_y * scale).ceil().max(0.0) as i32,
            vp_bot_px: (viewport_bottom * scale).floor().max(0.0) as i32,
            surf_px: [pm.width(), pm.height()],
        },
    );

    let mut header_title = String::from("Agent 会话 (");
    crate::render::layout_kit::push_u64_dec(&mut header_title, total_groups as u64);
    header_title.push(')');
    let header_tw = estimate_text_width_dp(&header_title, 13.0);
    push_text(
        texts,
        header_title,
        origin_x + 14.0,
        y + 10.0,
        header_tw + 8.0,
        18.0,
        TextRole::BodyBold,
        13.0,
        palette.text,
    );
    let (pill_txt, pill_tone) = resolve_summary_pill(m3);
    let (pill_bg, pill_fg) = tone_pill_colors(palette, &pill_tone);
    let is_hc = crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc;
    let pill_border = is_hc.then_some(palette.border);
    let pill_w = (estimate_text_width_dp(&pill_txt, 11.0) + 16.0).clamp(44.0, 168.0);
    let pill_x = origin_x + 14.0 + header_tw + 8.0;
    if pill_x + pill_w < origin_x + content_w - 68.0 {
        draw_pill(
            pm,
            pill_x,
            y + 8.0,
            pill_w,
            22.0,
            11.0,
            pill_bg,
            pill_border,
            scale,
        );
        crate::main_window::controls::push_text_centered(
            texts,
            fit_dp(&pill_txt, pill_w - 10.0, 11.0),
            pill_x,
            y + 11.0,
            pill_w,
            16.0,
            TextRole::BodyBold,
            11.0,
            pill_fg,
        );
    }

    let cfg_w = 54.0_f32;
    let cfg_x = origin_x + content_w - 14.0 - cfg_w;
    let cfg_y = y + 7.0;
    draw_action_button(
        pm,
        texts,
        hits,
        cfg_x,
        cfg_y,
        cfg_w,
        24.0,
        scale,
        "配置…",
        false,
        HitAction::OpenAgentsSettings,
        palette,
    );
    if let Some(last) = hits.last_mut() {
        last.tooltip = Some(vec!["打开 Agent 监控设置".to_string()]);
    }

    draw_seam(
        pm,
        origin_x + 12.0,
        y + 36.0,
        content_w - 24.0,
        scale,
        palette,
    );
    let mut ay = y + 46.0;

    if total_groups == 0 && ay + 24.0 <= viewport_bottom {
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

    let visible_groups = &m3.agent_groups[..shown_groups];
    let badge_col_x =
        compute_parent_badge_col_x(visible_groups, origin_x, content_w, narrow_parent);

    for grp in visible_groups {
        if grp.is_orphan {
            for sub in &grp.subagents {
                if ay + ORPHAN_ROW_H_DP >= body_y - 16.0 && ay + ORPHAN_ROW_H_DP <= viewport_bottom
                {
                    render_orphan_row(
                        pm,
                        texts,
                        hits,
                        sub,
                        icons,
                        origin_x,
                        ay,
                        content_w,
                        ov.tick_delta_secs,
                        scale,
                        is_dark,
                        palette,
                    );
                }
                ay += ORPHAN_ROW_H_DP;
            }
            continue;
        }
        let is_collapsed = ov.collapsed_groups.contains(&grp.id);
        let sub_total = grp.subagents.len();
        let is_sub_exp = ov.expanded_subagents.contains(&grp.id);
        let sub_shown = if is_collapsed {
            0
        } else if is_sub_exp {
            sub_total
        } else {
            sub_total.min(POPUP_MAX_DEFAULT_SUBAGENTS)
        };
        let group_h = PARENT_ROW_H_DP
            + sub_shown as f32 * CHILD_ROW_H_DP
            + if !is_collapsed && sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
                24.0
            } else {
                0.0
            };
        if ay > viewport_bottom || ay + group_h < body_y - 16.0 {
            ay += group_h;
            continue;
        }
        if ay + PARENT_ROW_H_DP >= body_y - 16.0 && ay + PARENT_ROW_H_DP <= viewport_bottom {
            render_parent_row(
                pm,
                texts,
                hits,
                grp,
                icons,
                origin_x,
                ay,
                content_w,
                badge_col_x,
                narrow_parent,
                is_collapsed,
                sub_total,
                ov.tick_delta_secs,
                scale,
                is_dark,
                palette,
            );
        }
        ay += PARENT_ROW_H_DP;

        if !is_collapsed {
            for (si, sub) in grp.subagents.iter().take(sub_shown).enumerate() {
                if ay + CHILD_ROW_H_DP > viewport_bottom || ay + CHILD_ROW_H_DP < body_y - 16.0 {
                    ay += CHILD_ROW_H_DP;
                    continue;
                }
                let is_last = si + 1 == sub_shown && sub_total <= POPUP_MAX_DEFAULT_SUBAGENTS;
                render_child_row(
                    pm,
                    texts,
                    hits,
                    sub,
                    icons,
                    origin_x,
                    ay,
                    content_w,
                    is_last,
                    ov.tick_delta_secs,
                    scale,
                    is_dark,
                    palette,
                );
                ay += CHILD_ROW_H_DP;
            }
            if sub_total > POPUP_MAX_DEFAULT_SUBAGENTS {
                if ay + 24.0 <= viewport_bottom && ay + 24.0 >= body_y - 16.0 {
                    let rem = sub_total - POPUP_MAX_DEFAULT_SUBAGENTS;
                    let lbl = if is_sub_exp {
                        "收起子代理".to_string()
                    } else {
                        let mut s = String::from("展开其余 ");
                        crate::render::layout_kit::push_u64_dec(&mut s, rem as u64);
                        s.push_str(" 个子代理");
                        s
                    };
                    crate::render::icons::draw_chevron_vertical(
                        pm,
                        (origin_x + 40.0) * scale,
                        (ay + 12.0) * scale,
                        9.0 * scale,
                        is_sub_exp,
                        hex_color(palette.accent_link, 255),
                    );
                    push_text(
                        texts,
                        lbl,
                        origin_x + 48.0,
                        ay + 4.0,
                        content_w - 64.0,
                        16.0,
                        TextRole::BodyBold,
                        11.0,
                        palette.accent_link,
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
    }
    if total_groups > POPUP_MAX_DEFAULT_GROUPS
        && ay + 24.0 <= viewport_bottom
        && ay + 24.0 >= body_y - 16.0
    {
        let rem = total_groups - POPUP_MAX_DEFAULT_GROUPS;
        let lbl = if ov.agents_expand_all {
            "收起".to_string()
        } else {
            let mut s = String::from("展开全部 (+");
            crate::render::layout_kit::push_u64_dec(&mut s, rem as u64);
            s.push(')');
            s
        };
        let (ht, pt) =
            crate::main_window::anim::frame_hover_press(&HitAction::ToggleAgentExpandAll);
        if ht > 0.01 || pt > 0.01 {
            let a = (52.0 * ht + 38.0 * pt).round().clamp(1.0, 120.0) as u8;
            crate::render::canvas::fill_rounded_rect(
                pm,
                (origin_x + 12.0) * scale,
                ay * scale,
                (content_w - 24.0) * scale,
                24.0 * scale,
                6.0 * scale,
                hex_color(palette.well_inset, a),
            );
        }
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
            palette.accent_link,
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

#[inline(never)]
fn resolve_summary_pill(m3: &M3ViewData) -> (String, String) {
    if !m3.agent_summary_text.is_empty() {
        return (m3.agent_summary_text.clone(), m3.agent_summary_tone.clone());
    }
    let (mut w_m, mut w_s, mut r_m, mut r_s, mut c_m, mut c_s, mut standby) =
        (0usize, 0usize, 0usize, 0usize, 0usize, 0usize, 0usize);
    for g in &m3.agent_groups {
        if !g.is_orphan {
            match g.parent.phase {
                AgentPhase::WaitingApproval => w_m += 1,
                AgentPhase::Running => r_m += 1,
                AgentPhase::Completed => c_m += 1,
                AgentPhase::Waiting => standby += 1,
                AgentPhase::Error | AgentPhase::Idle => {}
            }
        }
        for s in &g.subagents {
            match s.phase {
                AgentPhase::WaitingApproval => w_s += 1,
                AgentPhase::Running => r_s += 1,
                AgentPhase::Completed => c_s += 1,
                AgentPhase::Waiting => standby += 1,
                AgentPhase::Error | AgentPhase::Idle => {}
            }
        }
    }
    if w_m + w_s > 0 {
        let mut msg = String::with_capacity(24);
        if w_m == 0 {
            crate::render::layout_kit::push_u64_dec(&mut msg, w_s as u64);
            msg.push_str(" 个子代理待审批");
        } else if w_s > 0 {
            crate::render::layout_kit::push_u64_dec(&mut msg, w_m as u64);
            msg.push_str(" 主 · ");
            crate::render::layout_kit::push_u64_dec(&mut msg, w_s as u64);
            msg.push_str(" 子待审批");
        } else {
            crate::render::layout_kit::push_u64_dec(&mut msg, w_m as u64);
            msg.push_str(" 个待审批");
        }
        return (msg, "warning".to_string());
    }
    if r_m + r_s > 0 {
        let mut msg = String::with_capacity(24);
        return if r_s == 0 {
            crate::render::layout_kit::push_u64_dec(&mut msg, r_m as u64);
            msg.push_str(" 个活跃");
            (msg, "info".to_string())
        } else if r_m > 0 {
            crate::render::layout_kit::push_u64_dec(&mut msg, r_m as u64);
            msg.push_str(" 主 · ");
            crate::render::layout_kit::push_u64_dec(&mut msg, r_s as u64);
            msg.push_str(" 子活跃");
            (msg, "info".to_string())
        } else {
            crate::render::layout_kit::push_u64_dec(&mut msg, r_s as u64);
            msg.push_str(" 个子代理活跃");
            (msg, "subagent".to_string())
        };
    }
    if c_m + c_s > 0 {
        let lbl = if c_m == 0 {
            "子代理已完成"
        } else {
            "刚刚完成"
        };
        return (lbl.to_string(), "ok".to_string());
    }
    if standby > 0 {
        let mut msg = String::with_capacity(16);
        crate::render::layout_kit::push_u64_dec(&mut msg, standby as u64);
        msg.push_str(" 个等待中");
        return (msg, "waiting".to_string());
    }
    ("空闲".to_string(), "muted".to_string())
}

fn tone_pill_colors<'a>(palette: &'a SemanticPalette, tone: &str) -> (&'a str, &'a str) {
    match tone {
        "warning" => (palette.warning_surface, palette.status_warning_text),
        "info" => (palette.well_inset, palette.status_info_text),
        "subagent" => (palette.subagent_surface, palette.subagent),
        "ok" => (palette.well_inset, palette.status_ok_text),
        "waiting" => (palette.status_waiting_tint, palette.status_waiting_text),
        _ => (palette.well_inset, palette.status_muted_text),
    }
}

/// D-35 active Orca Bot badge (`draw_bot_glyph` + `"Bot"`, integer `10dp`, cyan high contrast).
#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_bot_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    x: f32,
    y: f32,
    scale: f32,
    is_dark: bool,
) {
    const BOT_W: f32 = 34.0;
    let tok = crate::render::surface_tokens::BotBadgeTokens::resolve(is_dark);
    crate::render::canvas::fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        BOT_W * scale,
        16.0 * scale,
        8.0 * scale,
        crate::render::surface_tokens::rgba_color(tok.bg),
    );
    if crate::render::palette_presets::active_frame_palette()
        == crate::state_dashboard::PaletteId::Hc
    {
        crate::render::canvas::stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            BOT_W * scale,
            16.0 * scale,
            8.0 * scale,
            1.0,
            crate::render::surface_tokens::rgba_color(tok.fg),
        );
    }
    crate::render::icons::draw_bot_glyph(
        pm,
        (x + 7.5) * scale,
        (y + 8.0) * scale,
        9.0 * scale,
        crate::render::surface_tokens::rgba_color(tok.fg),
    );
    crate::main_window::controls::push_text_centered(
        texts,
        "Bot",
        x + 12.0,
        y + 1.0,
        20.0,
        14.0,
        TextRole::BodyBold,
        10.0,
        tok.fg_hex,
    );
    hits.push(HitRegion {
        x,
        y,
        w: BOT_W,
        h: 16.0,
        action: HitAction::None,
        tooltip: Some(vec!["Orca 机器人".to_string()]),
    });
}

#[cfg(test)]
#[path = "overview_agents_tests.rs"]
mod badge_col_tests;
