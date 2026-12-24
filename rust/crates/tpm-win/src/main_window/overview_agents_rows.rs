#![forbid(unsafe_code)]

//! Parent/child row rendering and pill helpers for `overview_agents.rs`
//! (split to keep every `.rs` strictly `<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::agent::source_label;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::main_window::tab_overview::draw_brand_icon;
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color, stroke_rounded_rect};
use crate::render::icons::{draw_branch_rail, draw_chevron, draw_phase_icon, PhaseIconKind};
use crate::state::{AgentPhase, AgentRowView};
use crate::state_m3::AgentGroupView;
use crate::win32_sys::dwrite::TextRole;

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
    let (dot_hex, text_hex) = phase_dot_text(palette, eff_phase);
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
        phase_icon_kind(eff_phase),
        hex_color(dot_hex, 255),
        hex_color(palette.card, 255),
    );
    cx += 13.0;
    draw_brand_icon(
        pm,
        icons,
        &grp.parent.brand_id,
        cx,
        ay + 9.0,
        14.0,
        scale,
        is_dark,
    );
    cx += 19.0;

    let elapsed_txt = &grp.parent.elapsed_label;
    // Fixed right columns align status & elapsed cleanly across every row.
    let elapsed_col_w = if parent_wrap { 0.0 } else { 42.0 };
    let status_txt = grp.display_status();
    let status_col_w = if parent_wrap { 0.0 } else { 96.0 };
    let right_edge = origin_x + content_w - 14.0 - elapsed_col_w - status_col_w;

    let main_badge_w = 20.0_f32;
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
        (estimate_text_width_dp(&branch_txt, 9.5) + 12.0).max(30.0)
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
        (estimate_text_width_dp(src_txt, 9.5) + 10.0).min(64.0)
    } else {
        0.0
    };
    let badge_reserve = main_badge_w
        + 4.0
        + if branch_w > 0.0 { branch_w + 4.0 } else { 0.0 }
        + if orca_w > 0.0 { orca_w + 4.0 } else { 0.0 }
        + if src_w > 0.0 { src_w + 4.0 } else { 0.0 };
    let title_budget = (right_edge - cx - badge_reserve - 6.0).max(52.0);
    let shown_title = fit_dp(&grp.parent.title, title_budget, 12.0);
    let shown_tw = estimate_text_width_dp(&shown_title, 12.0).min(title_budget);
    push_text(
        texts,
        shown_title,
        cx,
        ay + 7.5,
        title_budget + 2.0,
        18.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    let mut bx = cx + shown_tw + 6.0;

    if bx + main_badge_w <= right_edge + 2.0 {
        draw_pill(
            pm,
            bx,
            ay + 8.0,
            main_badge_w,
            16.0,
            8.0,
            palette.well_inset,
            None,
            scale,
        );
        push_text(
            texts,
            "主",
            bx + 5.0,
            ay + 9.0,
            12.0,
            14.0,
            TextRole::BodyBold,
            9.5,
            palette.text_secondary,
        );
        bx += main_badge_w + 4.0;
    }

    if branch_w > 0.0 && bx + branch_w <= right_edge + 2.0 {
        let (bbg, bfg) = if has_waiting_sub {
            (palette.warning_surface, palette.status_warning_text)
        } else {
            (palette.subagent_surface, palette.subagent)
        };
        draw_pill(pm, bx, ay + 8.0, branch_w, 16.0, 8.0, bbg, None, scale);
        push_text(
            texts,
            branch_txt,
            bx + 6.0,
            ay + 9.0,
            branch_w - 8.0,
            14.0,
            TextRole::BodyBold,
            9.5,
            bfg,
        );
        bx += branch_w + 4.0;
    }

    if orca_w > 0.0 && bx + orca_w <= right_edge + 2.0 {
        draw_orca_pill(pm, texts, icons, bx, ay + 8.0, scale, is_dark, palette);
        bx += orca_w + 4.0;
    }

    if src_w > 0.0 && bx + src_w <= right_edge + 2.0 {
        draw_pill(
            pm,
            bx,
            ay + 8.0,
            src_w,
            16.0,
            4.0,
            palette.well_inset,
            Some(palette.border_subtle),
            scale,
        );
        push_text(
            texts,
            fit_dp(src_txt, src_w - 8.0, 9.5),
            bx + 5.0,
            ay + 9.0,
            src_w - 6.0,
            14.0,
            TextRole::Body,
            9.5,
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
        let st_w = estimate_text_width_dp(&st_fit, 11.0).min(status_col_w - 6.0);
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
        let ew = estimate_text_width_dp(elapsed_txt, 10.5);
        push_text(
            texts,
            elapsed_txt,
            origin_x + content_w - 14.0 - ew,
            ay + 9.0,
            ew + 4.0,
            14.0,
            TextRole::Numeric,
            10.5,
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
    let (sdot_hex, stext_hex) = phase_dot_text(palette, sub.phase);
    draw_phase_icon(
        pm,
        (origin_x + 56.0) * scale,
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
        origin_x + 66.0,
        ay + 7.0,
        12.0,
        scale,
        is_dark,
    );
    let mut sx = origin_x + 82.0;
    let role_txt = tpm_core::presentation::labels::format_subagent_role_zh(&sub.subagent_kind);
    let role_w = (estimate_text_width_dp(&role_txt, 9.5) + 10.0).clamp(32.0, 68.0);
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
    push_text(
        texts,
        fit_dp(&role_txt, role_w - 8.0, 9.5),
        sx + 5.0,
        ay + 6.0,
        role_w - 6.0,
        14.0,
        TextRole::BodyBold,
        9.5,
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
        fit_dp(&sub.title, smax, 11.5),
        sx,
        ay + 5.0,
        smax + 2.0,
        16.0,
        TextRole::Body,
        11.5,
        palette.text_secondary,
    );
    if sub_wrap {
        push_text(
            texts,
            fit_dp(&sub.status_text, content_w - 94.0, 10.5),
            origin_x + 82.0,
            ay + 21.0,
            content_w - 94.0,
            14.0,
            TextRole::Body,
            10.5,
            stext_hex,
        );
    } else {
        if !sub.status_text.is_empty() {
            let stx = origin_x + content_w - 14.0 - elapsed_col_w - status_col_w;
            let st_fit = fit_dp(&sub.status_text, status_col_w - 6.0, 10.5);
            let st_w = estimate_text_width_dp(&st_fit, 10.5).min(status_col_w - 6.0);
            push_text(
                texts,
                st_fit,
                stx + (status_col_w - 6.0 - st_w).max(0.0),
                ay + 6.0,
                status_col_w,
                14.0,
                TextRole::Body,
                10.5,
                stext_hex,
            );
        }
        if !sub.elapsed_label.is_empty() {
            let ew = estimate_text_width_dp(&sub.elapsed_label, 10.5);
            push_text(
                texts,
                &sub.elapsed_label,
                origin_x + content_w - 14.0 - ew,
                ay + 6.0,
                ew + 4.0,
                14.0,
                TextRole::Numeric,
                10.5,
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
    draw_brand_icon(pm, icons, "orca", x + 4.0, y + 3.0, 10.0, scale, is_dark);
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
    fill_rounded_rect(
        pm,
        x * scale,
        y * scale,
        w * scale,
        h * scale,
        r * scale,
        hex_color(bg_hex, 255),
    );
    if let Some(bhex) = border_hex {
        stroke_rounded_rect(
            pm,
            x * scale,
            y * scale,
            w * scale,
            h * scale,
            r * scale,
            1.0,
            hex_color(bhex, 255),
        );
    }
}

fn phase_dot_text(palette: &SemanticPalette, phase: AgentPhase) -> (&'static str, &'static str) {
    match phase {
        AgentPhase::Running => (palette.status_info_dot, palette.status_info_text),
        AgentPhase::WaitingApproval => (palette.status_warning_dot, palette.status_warning_text),
        AgentPhase::Waiting => (palette.status_waiting_dot, palette.status_waiting_text),
        AgentPhase::Completed => (palette.status_ok_dot, palette.status_ok_text),
        AgentPhase::Idle => (palette.status_muted_dot, palette.status_muted_text),
    }
}

fn phase_icon_kind(phase: AgentPhase) -> PhaseIconKind {
    match phase {
        AgentPhase::Running => PhaseIconKind::Running,
        AgentPhase::WaitingApproval => PhaseIconKind::WaitingApproval,
        AgentPhase::Waiting => PhaseIconKind::Waiting,
        AgentPhase::Completed => PhaseIconKind::Completed,
        AgentPhase::Idle => PhaseIconKind::Idle,
    }
}
