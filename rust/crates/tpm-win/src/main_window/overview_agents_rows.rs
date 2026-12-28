#![forbid(unsafe_code)]

//! Parent/child row rendering and pill helpers for `overview_agents.rs`
//! (split to keep every `.rs` strictly `<= 600 LOC`).

#[path = "overview_agents_subrows.rs"]
mod subrows;
pub(super) use self::subrows::{render_child_row, render_orphan_row};

use tiny_skia::PixmapMut;
use tpm_core::agent::source_label;
use tpm_core::presentation::SemanticPalette;

use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, HitAction, HitRegion, TextBufItem,
};
use crate::render::agent_row_grid::{OverviewRowCols, ELAPSED_COL_W_DP, OVERVIEW_STATUS_W_DP};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::{fill_rounded_rect, hex_color};
use crate::render::icons::{draw_chevron, draw_phase_icon};
use crate::render::layout_kit::{
    calibrated_numeric_width_dp, draw_resolved_icon_dp, phase_short_pill_label, phase_visual,
    resolve_row_elapsed, IconRef, ELAPSED_PLACEHOLDER,
};
use crate::state::{AgentPhase, AgentRowView};
use crate::state_m3::AgentGroupView;
use crate::win32_sys::dwrite::TextRole;

impl crate::main_window::MainWindowSurface {
    pub fn mark_snapshot_received(&mut self) {
        self.snapshot_received_at = std::time::Instant::now();
    }
    #[cfg(test)]
    pub const fn agent_clock_armed(&self) -> bool {
        self.agent_clock_armed
    }
    pub(crate) fn kill_agent_clock_timer(&mut self) {
        if self.agent_clock_armed {
            self.win
                .kill_timer(crate::main_window::MAIN_AGENT_CLOCK_TIMER_ID);
            self.agent_clock_armed = false;
        }
    }
    pub(crate) fn sync_agent_clock_timer(&mut self, state: &crate::state::ViewState) {
        let need = self.visible
            && self.active_tab == crate::state_m3::MainTab::Overview
            && crate::state_m3::has_active_overview_agent(state);
        if need && !self.agent_clock_armed {
            self.win
                .set_timer(crate::main_window::MAIN_AGENT_CLOCK_TIMER_ID, 1000);
            self.agent_clock_armed = true;
        } else if !need {
            self.kill_agent_clock_timer();
        }
    }
    pub fn on_agent_clock_timer(
        &mut self,
        state: &crate::state::ViewState,
        renderer: &crate::surfaces::SharedRenderer,
    ) {
        self.sync_agent_clock_timer(state);
        if self.agent_clock_armed
            && self.visible
            && self.active_tab == crate::state_m3::MainTab::Overview
        {
            let _ = self.render(state, renderer);
        }
    }
}

const PARENT_TITLE_OFFSET_DP: f32 = 60.0;
const PARENT_BADGE_W_DP: f32 = 24.0;
pub(super) const BOT_BADGE_W_DP: f32 = 34.0;
pub(super) const ORCA_PILL_W_DP: f32 = 38.0;

pub(super) struct ParentBadgeMetrics<'a> {
    pub has_waiting_sub: bool,
    pub branch_txt: String,
    pub branch_w: f32,
    #[cfg(test)]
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
    let reserve_w = PARENT_BADGE_W_DP
        + 4.0
        + if branch_w > 0.0 { branch_w + 4.0 } else { 0.0 }
        + if bot_w > 0.0 { bot_w + 4.0 } else { 0.0 }
        + if orca_w > 0.0 { orca_w + 4.0 } else { 0.0 }
        + if src_w > 0.0 { src_w + 4.0 } else { 0.0 };
    ParentBadgeMetrics {
        has_waiting_sub,
        branch_txt,
        branch_w,
        #[cfg(test)]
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
pub(super) fn draw_overview_right_cols(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    row: &AgentRowView,
    eff_phase: AgentPhase,
    tick_delta_secs: u64,
    cols: OverviewRowCols,
    pill_y: f32,
    text_y: f32,
    scale: f32,
    palette: &SemanticPalette,
) {
    let pv = phase_visual(eff_phase, palette);
    let st_bg = if eff_phase == AgentPhase::WaitingApproval {
        palette.warning_surface
    } else {
        pv.tint_hex
    };
    draw_pill(
        pm,
        cols.status_x,
        pill_y,
        OVERVIEW_STATUS_W_DP,
        20.0,
        10.0,
        st_bg,
        None,
        scale,
    );
    crate::main_window::controls::push_text_centered(
        texts,
        phase_short_pill_label(eff_phase),
        cols.status_x,
        pill_y + 2.5,
        OVERVIEW_STATUS_W_DP,
        15.0,
        if eff_phase == AgentPhase::WaitingApproval {
            TextRole::BodyBold
        } else {
            TextRole::Body
        },
        10.0,
        pv.text_hex,
    );
    let elapsed_txt = resolve_row_elapsed(row, tick_delta_secs);
    let (disp, col_hex) = if elapsed_txt.is_empty() {
        (ELAPSED_PLACEHOLDER, palette.text_tertiary)
    } else {
        (elapsed_txt.as_str(), palette.muted)
    };
    let tw = calibrated_numeric_width_dp(disp, 11.0).min(ELAPSED_COL_W_DP);
    push_text(
        texts,
        disp,
        (cols.time_right_x - tw).max(cols.time_x),
        text_y,
        ELAPSED_COL_W_DP + 6.0,
        16.0,
        TextRole::Numeric,
        11.0,
        col_hex,
    );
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
    _badge_col_x: f32,
    parent_wrap: bool,
    is_collapsed: bool,
    sub_total: usize,
    tick_delta_secs: u64,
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
    let cols = OverviewRowCols::compute(origin_x, content_w, false);
    if sub_total > 0 {
        draw_chevron(
            pm,
            (origin_x + 17.0) * scale,
            (ay + 16.0) * scale,
            14.0 * scale,
            !is_collapsed,
            hex_color(palette.muted, 255),
        );
        hits.push(HitRegion {
            x: origin_x + 10.0,
            y: ay + 4.0,
            w: 18.0,
            h: 24.0,
            action: HitAction::ToggleGroupCollapse(grp.id.clone()),
            tooltip: None,
        });
    }
    draw_phase_icon(
        pm,
        cols.phase_cx * scale,
        (ay + 16.0) * scale,
        10.0 * scale,
        pv.icon,
        hex_color(pv.color_hex, 255),
        hex_color(palette.card, 255),
    );
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&grp.parent.brand_id),
        cols.brand_x,
        ay + 8.0,
        cols.brand_size,
        scale,
        is_dark,
    );
    draw_pill(
        pm,
        cols.role_x,
        ay + 6.0,
        PARENT_BADGE_W_DP,
        20.0,
        10.0,
        palette.well_inset,
        None,
        scale,
    );
    crate::main_window::controls::push_text_centered(
        texts,
        "主",
        cols.role_x,
        ay + 8.5,
        PARENT_BADGE_W_DP,
        15.0,
        TextRole::BodyBold,
        10.0,
        palette.text_secondary,
    );

    draw_overview_right_cols(
        pm,
        texts,
        &grp.parent,
        eff_phase,
        tick_delta_secs,
        cols,
        ay + 6.0,
        ay + 8.0,
        scale,
        palette,
    );

    let bm = parent_badge_metrics(grp, parent_wrap, sub_total);
    let mut rx = cols.col4_right_x;
    let status_txt = grp.display_status();
    if grp.parent.is_bot
        && grp.parent.phase != AgentPhase::Idle
        && rx - BOT_BADGE_W_DP >= cols.title_x + 48.0
    {
        rx -= BOT_BADGE_W_DP;
        crate::main_window::overview_agents::draw_bot_pill(
            pm,
            texts,
            hits,
            rx,
            ay + 8.0,
            scale,
            is_dark,
        );
        rx -= 4.0;
    }
    if bm.orca_w > 0.0 && rx - ORCA_PILL_W_DP >= cols.title_x + 104.0 {
        rx -= ORCA_PILL_W_DP;
        draw_orca_pill(pm, texts, icons, rx, ay + 8.0, scale, is_dark, palette);
        rx -= 4.0;
    }
    if bm.branch_w > 0.0 && rx - bm.branch_w >= cols.title_x + 40.0 {
        rx -= bm.branch_w;
        let (bbg, bfg) = if bm.has_waiting_sub {
            (palette.warning_surface, palette.status_warning_text)
        } else {
            (palette.subagent_surface, palette.subagent)
        };
        draw_pill(pm, rx, ay + 8.0, bm.branch_w, 16.0, 8.0, bbg, None, scale);
        crate::main_window::controls::push_text_centered(
            texts,
            bm.branch_txt,
            rx,
            ay + 9.0,
            bm.branch_w,
            14.0,
            TextRole::BodyBold,
            10.0,
            bfg,
        );
        rx -= 4.0;
    }
    if !parent_wrap && !bm.src_txt.is_empty() && rx - bm.src_w >= cols.title_x + 120.0 {
        rx -= bm.src_w;
        draw_pill(
            pm,
            rx,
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
            rx,
            ay + 9.0,
            bm.src_w,
            14.0,
            TextRole::Body,
            10.0,
            palette.muted,
        );
        rx -= 4.0;
    }
    let avail = (rx - cols.title_x).max(32.0);
    let shown_title = fit_dp(&grp.parent.title, avail, 12.0);
    let fitted_title_w = estimate_text_width_dp(&shown_title, 12.0).min(avail);
    push_text(
        texts,
        shown_title,
        cols.title_x,
        ay + 7.5,
        (fitted_title_w + 2.0).min(avail + 2.0),
        18.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    if parent_wrap {
        if let Some(trimmed) = non_duplicate_status_text(&status_txt, eff_phase) {
            let lw = (content_w - 134.0).max(40.0);
            push_text(
                texts,
                fit_dp(trimmed, lw, 11.0),
                cols.title_x,
                ay + 27.0,
                lw,
                16.0,
                TextRole::Body,
                11.0,
                pv.text_hex,
            );
        }
    } else {
        push_wide_inline_status(
            texts,
            &status_txt,
            eff_phase,
            cols.title_x,
            fitted_title_w,
            rx,
            ay + 8.0,
            11.0,
            palette,
        );
    }
}

pub(super) fn non_duplicate_status_text(raw_status: &str, eff_phase: AgentPhase) -> Option<&str> {
    let trimmed = raw_status.trim();
    if trimmed.is_empty() || trimmed == phase_short_pill_label(eff_phase) {
        None
    } else {
        Some(trimmed)
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn push_wide_inline_status(
    texts: &mut Vec<TextBufItem>,
    raw_status: &str,
    eff_phase: AgentPhase,
    title_x: f32,
    fitted_title_w: f32,
    rx: f32,
    y: f32,
    font_dp: f32,
    palette: &SemanticPalette,
) {
    let Some(trimmed) = non_duplicate_status_text(raw_status, eff_phase) else {
        return;
    };
    let sx = title_x + fitted_title_w + 8.0;
    let rem = rx - sx;
    if rem >= 48.0 {
        let shown = fit_dp(trimmed, rem, font_dp);
        if !shown.is_empty() {
            push_text(
                texts,
                shown,
                sx,
                y,
                rem,
                16.0,
                TextRole::Body,
                font_dp,
                palette.muted,
            );
        }
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(super) fn draw_orca_pill(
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
        ORCA_PILL_W_DP,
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
        x + 3.0,
        y + 3.5,
        9.0,
        scale,
        is_dark,
    );
    push_text(
        texts,
        "Orca",
        x + 13.5,
        y + 1.5,
        23.0,
        13.0,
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
