#![forbid(unsafe_code)]

//! Parent/child row rendering and pill helpers for `overview_agents.rs`
//! (split to keep every `.rs` strictly `<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::agent::source_label;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::icons::{draw_branch_rail, draw_chevron, draw_phase_icon};
use crate::render::layout_kit::{draw_resolved_icon_dp, phase_visual, IconRef};
use crate::state::{AgentPhase, AgentRowView};
use crate::state_m3::AgentGroupView;
use crate::win32_sys::dwrite::TextRole;

const PARENT_TITLE_OFFSET_DP: f32 = 60.0;
const MAIN_BADGE_W_DP: f32 = 20.0;
const BOT_BADGE_W_DP: f32 = 40.0;
const ELAPSED_COL_W_DP: f32 = 42.0;

pub(super) struct ParentBadgeMetrics<'a> {
    pub has_waiting_sub: bool,
    pub branch_txt: String,
    pub branch_w: f32,
    pub bot_w: f32,
    pub orca_w: f32,
    pub src_txt: &'a str,
    pub src_w: f32,
    pub reserve_w: f32,
}

pub(super) fn parent_badge_metrics<'a>(
    grp: &'a AgentGroupView,
    parent_wrap: bool,
    sub_total: usize,
) -> ParentBadgeMetrics<'a> {
    let has_waiting_sub = grp
        .subagents
        .iter()
        .any(|s| s.phase == AgentPhase::WaitingApproval);
    let branch_txt = if has_waiting_sub {
        format!("{sub_total} 子·审")
    } else {
        format!("{sub_total} 子")
    };
    let branch_w = if sub_total > 0 {
        (estimate_text_width_dp(&branch_txt, 10.0) / 1.06 + 10.0).max(32.0)
    } else {
        0.0
    };
    let bot_w = if grp.parent.is_bot {
        BOT_BADGE_W_DP
    } else {
        0.0
    };
    let orca_w = if grp.parent.is_orca { 44.0 } else { 0.0 };
    // Avoid redundant `"Orca 会话"` chip when the `Orca` brand badge is already shown.
    let src_txt = if grp.parent.is_orca && grp.parent.source == "orca_session" {
        ""
    } else {
        source_label(&grp.parent.source)
    };
    let src_w = if !parent_wrap && !src_txt.is_empty() {
        (estimate_text_width_dp(src_txt, 10.0) + 10.0).min(68.0)
    } else {
        0.0
    };
    let reserve_w = MAIN_BADGE_W_DP
        + 4.0
        + if branch_w > 0.0 { branch_w + 4.0 } else { 0.0 }
        + if bot_w > 0.0 { bot_w + 4.0 } else { 0.0 }
        + if orca_w > 0.0 { orca_w + 4.0 } else { 0.0 }
        + if src_w > 0.0 { src_w + 4.0 } else { 0.0 };
    ParentBadgeMetrics {
        has_waiting_sub,
        branch_txt,
        branch_w,
        bot_w,
        orca_w,
        src_txt,
        src_w,
        reserve_w,
    }
}

/// Shared horizontal X coordinate aligning every sibling parent row's `"主"` badge column,
/// clamped left of the right-hand status/elapsed cluster across all visible rows.
pub(super) fn compute_parent_badge_col_x(
    groups: &[AgentGroupView],
    origin_x: f32,
    content_w: f32,
    parent_wrap: bool,
) -> f32 {
    let title_cx = origin_x + PARENT_TITLE_OFFSET_DP;
    // AR-R6-3: Always reserve `ELAPSED_COL_W_DP` on line 1 even under narrow `parent_wrap`.
    let right_edge =
        origin_x + content_w - 14.0 - ELAPSED_COL_W_DP - if parent_wrap { 0.0 } else { 96.0 };
    let mut max_title_w = 0.0_f32;
    let mut max_allowed_x = right_edge;
    for grp in groups {
        let bm = parent_badge_metrics(grp, parent_wrap, grp.subagents.len());
        max_allowed_x = max_allowed_x.min(right_edge - bm.reserve_w);
        max_title_w = max_title_w.max(estimate_text_width_dp(&grp.parent.title, 12.0));
    }
    let min_x = title_cx + 52.0 + 6.0;
    let desired = title_cx + max_title_w + 6.0;
    desired.max(min_x).min(max_allowed_x.max(title_cx + 40.0))
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_parent_row(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    grp: &AgentGroupView,
    icons: &BrandIconPool,
    origin_x: f32,
    ay: f32,
    content_w: f32,
    badge_col_x: f32,
    parent_wrap: bool,
    is_collapsed: bool,
    sub_total: usize,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    let eff_phase = if is_collapsed {
        grp.collapsed_phase
    } else {
        grp.parent.phase
    };
    let pv = phase_visual(eff_phase, palette);
    let (dot_hex, text_hex) = (pv.color_hex, pv.text_hex);
    let mut cx = origin_x + 10.0;
    if sub_total > 0 {
        draw_chevron(
            pm,
            (cx + 7.0) * scale,
            (ay + 16.0) * scale,
            14.0 * scale,
            !is_collapsed,
            hex_color(palette.muted, 255),
        );
        hits.push(HitRegion {
            x: cx,
            y: ay + 4.0,
            w: 18.0,
            h: 24.0,
            action: HitAction::ToggleGroupCollapse(grp.id.clone()),
            tooltip: None,
        });
    }
    cx += 18.0;
    draw_phase_icon(
        pm,
        (cx + 4.0) * scale,
        (ay + 16.0) * scale,
        10.0 * scale,
        pv.icon,
        hex_color(dot_hex, 255),
        hex_color(palette.card, 255),
    );
    cx += 13.0;
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&grp.parent.brand_id),
        cx,
        ay + 9.0,
        14.0,
        scale,
        is_dark,
    );
    cx += 19.0;

    let elapsed_txt = &grp.parent.elapsed_label;
    // Fixed right columns align status & elapsed cleanly across every row (AR-R6-3).
    let elapsed_col_w = ELAPSED_COL_W_DP;
    let status_txt = grp.display_status();
    let status_col_w = if parent_wrap { 0.0 } else { 96.0 };
    let right_edge = origin_x + content_w - 14.0 - elapsed_col_w - status_col_w;

    let bm = parent_badge_metrics(grp, parent_wrap, sub_total);
    let _ = badge_col_x;
    let max_title_budget = (right_edge - bm.reserve_w - cx - 8.0).max(40.0);
    let shown_title = fit_dp(&grp.parent.title, max_title_budget, 12.0);
    let shown_title_w = (estimate_text_width_dp(&shown_title, 12.0) / 1.06).min(max_title_budget);
    push_text(
        texts,
        shown_title,
        cx,
        ay + 7.5,
        max_title_budget + 2.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    let mut bx = cx + shown_title_w + 8.0;

    if bx + MAIN_BADGE_W_DP <= right_edge + 2.0 {
        draw_pill(
            pm,
            bx,
            ay + 8.0,
            MAIN_BADGE_W_DP,
            16.0,
            8.0,
            palette.well_inset,
            None,
            scale,
        );
        crate::main_window::controls::push_text_centered(
            texts,
            "主",
            bx,
            ay + 9.0,
            MAIN_BADGE_W_DP,
            14.0,
            TextRole::BodyBold,
            10.0,
            palette.text_secondary,
        );
        bx += MAIN_BADGE_W_DP + 4.0;
    }

    if bm.branch_w > 0.0 && bx + bm.branch_w <= right_edge + 2.0 {
        let (bbg, bfg) = if bm.has_waiting_sub {
            (palette.warning_surface, palette.status_warning_text)
        } else {
            (palette.subagent_surface, palette.subagent)
        };
        draw_pill(pm, bx, ay + 8.0, bm.branch_w, 16.0, 8.0, bbg, None, scale);
        crate::main_window::controls::push_text_centered(
            texts,
            bm.branch_txt,
            bx,
            ay + 9.0,
            bm.branch_w,
            14.0,
            TextRole::BodyBold,
            10.0,
            bfg,
        );
        bx += bm.branch_w + 4.0;
    }

    if bm.bot_w > 0.0 && bx + bm.bot_w <= right_edge + 2.0 {
        crate::main_window::overview_agents::draw_bot_pill(
            pm,
            texts,
            hits,
            bx,
            ay + 8.0,
            scale,
            is_dark,
        );
        bx += bm.bot_w + 4.0;
    }

    if bm.orca_w > 0.0 && bx + bm.orca_w <= right_edge + 2.0 {
        draw_orca_pill(pm, texts, icons, bx, ay + 8.0, scale, is_dark, palette);
        bx += bm.orca_w + 4.0;
    }

    if bm.src_w > 0.0 && bx + bm.src_w <= right_edge + 2.0 {
        draw_pill(
            pm,
            bx,
            ay + 8.0,
            bm.src_w,
            16.0,
            8.0,
            palette.well_inset,
            None,
            scale,
        );
        crate::main_window::controls::push_text_centered(
            texts,
            fit_dp(bm.src_txt, bm.src_w - 6.0, 10.0),
            bx,
            ay + 9.0,
            bm.src_w,
            14.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
    }

    if parent_wrap {
        push_text(
            texts,
            fit_dp(&status_txt, content_w - 76.0, 11.0),
            cx,
            ay + 26.0,
            content_w - 76.0,
            16.0,
            TextRole::Body,
            11.0,
            text_hex,
        );
    } else {
        let sx = origin_x + content_w - 14.0 - elapsed_col_w - status_col_w;
        let st_fit = fit_dp(&status_txt, status_col_w - 6.0, 11.0);
        let st_w = status_text_width_dp(&st_fit, 11.0).min(status_col_w - 6.0);
        push_text(
            texts,
            st_fit,
            sx + (status_col_w - 6.0 - st_w).max(0.0),
            ay + 8.5,
            status_col_w,
            16.0,
            TextRole::Body,
            11.0,
            text_hex,
        );
    }
    if !elapsed_txt.is_empty() {
        let ew = estimate_text_width_dp(elapsed_txt, 11.0);
        push_text(
            texts,
            elapsed_txt,
            origin_x + content_w - 14.0 - ew,
            ay + 9.0,
            ew + 4.0,
            16.0,
            TextRole::Numeric,
            11.0,
            palette.muted,
        );
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn render_child_row(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    sub: &AgentRowView,
    icons: &BrandIconPool,
    origin_x: f32,
    ay: f32,
    content_w: f32,
    sh: f32,
    sub_wrap: bool,
    is_last: bool,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    draw_branch_rail(
        pm,
        (origin_x + 34.0) * scale,
        ay * scale,
        sh * scale,
        scale,
        is_last,
        hex_color(palette.subagent_rail, 255),
    );
    let spv = phase_visual(sub.phase, palette);
    let (sdot_hex, stext_hex) = (spv.color_hex, spv.text_hex);
    draw_phase_icon(
        pm,
        (origin_x + 56.0) * scale,
        (ay + 13.0) * scale,
        8.5 * scale,
        spv.icon,
        hex_color(sdot_hex, 255),
        hex_color(palette.card, 255),
    );
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&sub.brand_id),
        origin_x + 66.0,
        ay + 7.0,
        12.0,
        scale,
        is_dark,
    );
    let mut sx = origin_x + 82.0;
    let role_txt = tpm_core::presentation::labels::format_subagent_role_zh(&sub.subagent_kind);
    let role_w = (estimate_text_width_dp(&role_txt, 10.0) + 10.0).clamp(32.0, 68.0);
    draw_pill(
        pm,
        sx,
        ay + 5.0,
        role_w,
        16.0,
        8.0,
        palette.subagent_surface,
        None,
        scale,
    );
    crate::main_window::controls::push_text_centered(
        texts,
        fit_dp(&role_txt, role_w - 6.0, 10.0),
        sx,
        ay + 6.0,
        role_w,
        14.0,
        TextRole::BodyBold,
        10.0,
        palette.subagent,
    );
    sx += role_w + 5.0;

    if sub.is_orca {
        draw_orca_pill(pm, texts, icons, sx, ay + 5.0, scale, is_dark, palette);
        sx += 48.0;
    }

    let elapsed_col_w = if sub_wrap { 0.0 } else { 42.0 };
    let status_col_w = if sub_wrap { 0.0 } else { 96.0 };
    let right_reserve = if sub_wrap {
        14.0
    } else {
        14.0 + elapsed_col_w + status_col_w
    };
    let smax = (origin_x + content_w - sx - right_reserve).max(40.0);
    push_text(
        texts,
        fit_dp(&sub.title, smax, 11.0),
        sx,
        ay + 5.0,
        smax + 2.0,
        16.0,
        TextRole::Body,
        11.0,
        palette.text_secondary,
    );
    if sub_wrap {
        push_text(
            texts,
            fit_dp(&sub.status_text, content_w - 94.0, 11.0),
            origin_x + 82.0,
            ay + 21.0,
            content_w - 94.0,
            16.0,
            TextRole::Body,
            11.0,
            stext_hex,
        );
    } else {
        if !sub.status_text.is_empty() {
            let stx = origin_x + content_w - 14.0 - elapsed_col_w - status_col_w;
            let st_fit = fit_dp(&sub.status_text, status_col_w - 6.0, 11.0);
            let st_w = status_text_width_dp(&st_fit, 11.0).min(status_col_w - 6.0);
            push_text(
                texts,
                st_fit,
                stx + (status_col_w - 6.0 - st_w).max(0.0),
                ay + 6.0,
                status_col_w,
                16.0,
                TextRole::Body,
                11.0,
                stext_hex,
            );
        }
        if !sub.elapsed_label.is_empty() {
            let ew = estimate_text_width_dp(&sub.elapsed_label, 11.0);
            push_text(
                texts,
                &sub.elapsed_label,
                origin_x + content_w - 14.0 - ew,
                ay + 6.0,
                ew + 4.0,
                16.0,
                TextRole::Numeric,
                11.0,
                palette.muted,
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
fn draw_orca_pill(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    icons: &BrandIconPool,
    x: f32,
    y: f32,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    draw_pill(
        pm,
        x,
        y,
        44.0,
        16.0,
        8.0,
        palette.subagent_surface,
        None,
        scale,
    );
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve("orca"),
        x + 4.0,
        y + 3.0,
        10.0,
        scale,
        is_dark,
    );
    push_text(
        texts,
        "Orca",
        x + 16.0,
        y + 1.0,
        26.0,
        14.0,
        TextRole::BodyBold,
        10.0,
        palette.subagent,
    );
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_pill(
    pm: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    w: f32,
    h: f32,
    r: f32,
    bg_hex: &str,
    border_hex: Option<&str>,
    scale: f32,
) {
    if let Some(bhex) = border_hex {
        crate::render::canvas::draw_card(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            r * scale,
            hex_color(bg_hex, 255),
            hex_color(bhex, 255),
        );
    } else {
        fill_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            r * scale,
            hex_color(bg_hex, 255),
        );
    }
}

/// Calibrated advance width for right-aligned YaHei UI status labels (tightens `·` separator).
fn status_text_width_dp(text: &str, font_dp: f32) -> f32 {
    let mut w = 0.0_f32;
    for ch in text.chars() {
        let adv = if (ch as u32) >= 0x2100 {
            0.96
        } else if matches!(ch, ' ' | '·' | '.' | ',' | ':' | 'i' | 'l' | 'I') {
            0.30
        } else {
            0.54
        };
        w += adv * font_dp;
    }
    w
}
