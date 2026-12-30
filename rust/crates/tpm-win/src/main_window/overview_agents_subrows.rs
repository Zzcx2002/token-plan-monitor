#![forbid(unsafe_code)]

//! Orphan and nested subagent row renderers extracted from `overview_agents_rows.rs` (`<= 220 LOC`).

use tiny_skia::{Color, LineCap, PathBuilder, PixmapMut, Stroke, Transform};
use tpm_core::presentation::SemanticPalette;

use super::{
    draw_orca_pill, draw_overview_right_cols, draw_pill, non_duplicate_status_text,
    push_wide_inline_status, BOT_BADGE_W_DP, ORCA_PILL_W_DP,
};
use crate::main_window::controls::{
    estimate_text_width_dp, fit_dp, push_text, push_text_centered, HitRegion, TextBufItem,
};
use crate::render::agent_row_grid::{OverviewRowCols, OVERVIEW_RAIL_END_OFF_DP};
use crate::render::brand_icons::BrandIconPool;
use crate::render::canvas::hex_color;
use crate::render::layout_kit::{
    display_role_badge_zh, draw_resolved_icon_dp, phase_visual, role_badge_width_dp, IconRef,
};
use crate::state::{AgentPhase, AgentRowView};
use crate::win32_sys::dwrite::TextRole;

fn draw_overview_branch_rail(
    pixmap: &mut PixmapMut<'_>,
    x: f32,
    y: f32,
    row_h: f32,
    scale: f32,
    is_last: bool,
    color: Color,
) {
    let rail_x = x + 8.0 * scale;
    let mid_y = y + row_h * 0.5;
    let end_x = x + 15.5 * scale;
    let r = (4.0 * scale)
        .min((row_h * 0.5).max(0.5))
        .min((end_x - rail_x).max(0.5));
    let sw = 1.5 * scale;
    let mut pb = PathBuilder::new();
    pb.move_to(rail_x, y);
    pb.line_to(rail_x, (mid_y - r).max(y));
    pb.quad_to(rail_x, mid_y, rail_x + r, mid_y);
    pb.line_to(end_x, mid_y);
    if !is_last {
        pb.move_to(rail_x, (mid_y - r).max(y));
        pb.line_to(rail_x, y + row_h);
    }
    if let Some(path) = pb.finish() {
        let mut paint = tiny_skia::Paint {
            anti_alias: true,
            ..tiny_skia::Paint::default()
        };
        paint.set_color(color);
        let stroke = Stroke {
            width: sw,
            line_cap: LineCap::Round,
            ..Stroke::default()
        };
        pixmap.stroke_path(&path, &paint, &stroke, Transform::identity(), None);
    }
}

#[allow(clippy::too_many_arguments)]
fn draw_sub_trailing_badges(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    sub: &AgentRowView,
    icons: &BrandIconPool,
    cols: OverviewRowCols,
    badge_y: f32,
    min_title_w: f32,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) -> f32 {
    let mut rx = cols.col4_right_x;
    if sub.is_bot
        && sub.phase != AgentPhase::Idle
        && rx - BOT_BADGE_W_DP >= cols.title_x + min_title_w
    {
        rx -= BOT_BADGE_W_DP;
        crate::main_window::overview_agents::draw_bot_pill(
            pm, texts, hits, rx, badge_y, scale, is_dark,
        );
        rx -= 4.0;
    }
    if sub.is_orca && rx - ORCA_PILL_W_DP >= cols.title_x + min_title_w.max(104.0) {
        rx -= ORCA_PILL_W_DP;
        draw_orca_pill(pm, texts, icons, rx, badge_y, scale, is_dark, palette);
        rx -= 4.0;
    }
    rx
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(in crate::main_window) fn render_orphan_row(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    sub: &AgentRowView,
    icons: &BrandIconPool,
    origin_x: f32,
    ay: f32,
    content_w: f32,
    _row_h: f32,
    sub_wrap: bool,
    tick_delta_secs: u64,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    let spv = phase_visual(sub.phase, palette);
    let cols = OverviewRowCols::compute(origin_x, content_w, false);
    crate::main_window::overview_phase_timer::draw_and_record_overview_phase(
        pm,
        sub.phase,
        cols.phase_cx * scale,
        (ay + 15.0) * scale,
        10.0,
        scale,
        false,
        (origin_x * scale).ceil() as i32,
        ((origin_x + 41.0) * scale).floor() as i32,
        is_dark,
        palette,
    );
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&sub.brand_id),
        cols.brand_x,
        ay + 7.0,
        cols.brand_size,
        scale,
        is_dark,
    );
    let role_txt = display_role_badge_zh(&sub.subagent_kind, sub.is_orca);
    let rw = role_badge_width_dp(&role_txt);
    draw_pill(
        pm,
        cols.role_x,
        ay + 5.0,
        rw,
        20.0,
        10.0,
        palette.subagent_surface,
        None,
        scale,
    );
    push_text_centered(
        texts,
        &role_txt,
        cols.role_x,
        ay + 7.5,
        rw,
        15.0,
        TextRole::BodyBold,
        10.0,
        palette.subagent,
    );
    draw_overview_right_cols(
        pm,
        texts,
        sub,
        sub.phase,
        tick_delta_secs,
        cols,
        ay + 5.0,
        ay + 7.0,
        scale,
        palette,
    );
    let rx = draw_sub_trailing_badges(
        pm,
        texts,
        hits,
        sub,
        icons,
        cols,
        ay + 7.0,
        40.0,
        scale,
        is_dark,
        palette,
    );
    let avail = (rx - cols.title_x).max(32.0);
    let shown_title = fit_dp(&sub.title, avail, 12.0);
    let fitted_title_w = estimate_text_width_dp(&shown_title, 12.0).min(avail);
    push_text(
        texts,
        shown_title,
        cols.title_x,
        ay + 7.0,
        (fitted_title_w + 2.0).min(avail + 2.0),
        16.0,
        TextRole::BodyBold,
        12.0,
        palette.text,
    );
    if sub_wrap {
        if let Some(trimmed) = non_duplicate_status_text(&sub.status_text, sub.phase) {
            let lw = (content_w - (cols.title_x - origin_x) - 14.0).max(40.0);
            push_text(
                texts,
                fit_dp(trimmed, lw, 10.0),
                cols.title_x,
                ay + 23.0,
                lw,
                15.0,
                TextRole::Body,
                10.0,
                spv.text_hex,
            );
        }
    } else {
        push_wide_inline_status(
            texts,
            &sub.status_text,
            sub.phase,
            cols.title_x,
            fitted_title_w,
            rx,
            ay + 7.5,
            11.0,
            palette,
        );
    }
}

#[allow(clippy::too_many_arguments)]
#[inline(never)]
pub(in crate::main_window) fn render_child_row(
    pm: &mut PixmapMut<'_>,
    texts: &mut Vec<TextBufItem>,
    hits: &mut Vec<HitRegion>,
    sub: &AgentRowView,
    icons: &BrandIconPool,
    origin_x: f32,
    ay: f32,
    content_w: f32,
    sh: f32,
    sub_wrap: bool,
    is_last: bool,
    tick_delta_secs: u64,
    scale: f32,
    is_dark: bool,
    palette: &SemanticPalette,
) {
    let rail_col = hex_color(palette.subagent_rail, 255);
    draw_overview_branch_rail(
        pm,
        (origin_x + 34.0) * scale,
        ay * scale,
        26.0 * scale,
        scale,
        is_last,
        rail_col,
    );
    if !is_last && sh > 26.0 {
        let rx_px = (origin_x + 42.0) * scale;
        crate::render::icons::stroke_line(
            pm,
            &[(rx_px, (ay + 26.0) * scale), (rx_px, (ay + sh) * scale)],
            1.5 * scale,
            rail_col,
        );
    }
    let spv = phase_visual(sub.phase, palette);
    let cols = OverviewRowCols::compute(origin_x, content_w, true);
    let rail_end_px = ((origin_x + OVERVIEW_RAIL_END_OFF_DP) * scale).ceil();
    let half = 4.25 * scale;
    let phase_cx_px = (cols.phase_cx * scale)
        .max(rail_end_px + half)
        .min(cols.brand_x * scale - half - 1.0);
    // MainWindow Overview sub-row WaitingApproval strictly uses `W-C` (never `W-A`).
    crate::main_window::overview_phase_timer::draw_and_record_overview_phase(
        pm,
        sub.phase,
        phase_cx_px,
        (ay + 13.0) * scale,
        8.5,
        scale,
        true,
        rail_end_px as i32,
        (cols.brand_x * scale).floor() as i32,
        is_dark,
        palette,
    );
    draw_resolved_icon_dp(
        pm,
        icons,
        IconRef::resolve(&sub.brand_id),
        cols.brand_x,
        ay + 6.0,
        cols.brand_size,
        scale,
        is_dark,
    );
    let role_txt = display_role_badge_zh(&sub.subagent_kind, sub.is_orca);
    let role_w = role_badge_width_dp(&role_txt);
    draw_pill(
        pm,
        cols.role_x,
        ay + 3.0,
        role_w,
        20.0,
        10.0,
        palette.subagent_surface,
        None,
        scale,
    );
    push_text_centered(
        texts,
        &role_txt,
        cols.role_x,
        ay + 5.5,
        role_w,
        15.0,
        TextRole::BodyBold,
        10.0,
        palette.subagent,
    );
    draw_overview_right_cols(
        pm,
        texts,
        sub,
        sub.phase,
        tick_delta_secs,
        cols,
        ay + 3.0,
        ay + 5.0,
        scale,
        palette,
    );
    let rx = draw_sub_trailing_badges(
        pm,
        texts,
        hits,
        sub,
        icons,
        cols,
        ay + 5.0,
        36.0,
        scale,
        is_dark,
        palette,
    );
    let smax = (rx - cols.title_x).max(32.0);
    let shown_title = fit_dp(&sub.title, smax, 11.0);
    let fitted_title_w = estimate_text_width_dp(&shown_title, 11.0).min(smax);
    push_text(
        texts,
        shown_title,
        cols.title_x,
        ay + 5.0,
        (fitted_title_w + 2.0).min(smax + 2.0),
        16.0,
        TextRole::Body,
        11.0,
        palette.text_secondary,
    );
    if sub_wrap {
        if let Some(trimmed) = non_duplicate_status_text(&sub.status_text, sub.phase) {
            let lw = (content_w - (cols.title_x - origin_x) - 14.0).max(40.0);
            push_text(
                texts,
                fit_dp(trimmed, lw, 10.0),
                cols.title_x,
                ay + 22.0,
                lw,
                15.0,
                TextRole::Body,
                10.0,
                spv.text_hex,
            );
        }
    } else {
        push_wide_inline_status(
            texts,
            &sub.status_text,
            sub.phase,
            cols.title_x,
            fitted_title_w,
            rx,
            ay + 6.0,
            10.0,
            palette,
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::state_m3::AgentGroupView;
    use tpm_core::presentation::DARK_PALETTE;

    fn mk_row(phase: AgentPhase, status_text: &str, is_subagent: bool) -> AgentRowView {
        AgentRowView {
            title: "Antigravity · demo".into(),
            brand_id: "antigravity".into(),
            phase,
            status_text: status_text.into(),
            is_subagent,
            is_last_child: true,
            elapsed_label: String::new(),
            subagent_count: 0,
            subagent_kind: "调研".into(),
            elapsed_base_secs: None,
            is_orca: false,
            is_bot: false,
            source: "hook".into(),
            workspace: None,
        }
    }

    #[test]
    fn non_duplicate_status_suppresses_empty_and_matching_pill_labels() {
        assert_eq!(non_duplicate_status_text("", AgentPhase::Running), None);
        assert_eq!(non_duplicate_status_text("   ", AgentPhase::Waiting), None);
        assert_eq!(
            non_duplicate_status_text("执行中", AgentPhase::Running),
            None
        );
        assert_eq!(
            non_duplicate_status_text("已完成", AgentPhase::Completed),
            None
        );
        assert_eq!(
            non_duplicate_status_text("待审批", AgentPhase::WaitingApproval),
            None
        );
        assert_eq!(
            non_duplicate_status_text("等待中", AgentPhase::Waiting),
            None
        );
        for (raw, phase) in [
            ("等待子任务", AgentPhase::Waiting),
            ("思考中", AgentPhase::Running),
            ("等待审批 · Bash", AgentPhase::WaitingApproval),
            ("执行 cargo test", AgentPhase::Running),
        ] {
            assert_eq!(non_duplicate_status_text(raw, phase), Some(raw));
        }
    }

    #[test]
    fn narrow_wrap_rows_suppress_duplicate_line2_and_keep_descriptive_status() -> Result<(), String>
    {
        let mut pm = tiny_skia::Pixmap::new(420, 120).ok_or("pixmap")?;
        let icons = BrandIconPool::global();
        let (ox, cw, ay) = (16.0_f32, 380.0_f32, 10.0_f32);
        let os = OverviewRowCols::compute(ox, cw, true);
        let op = OverviewRowCols::compute(ox, cw, false);
        let (mut texts, mut hits) = (Vec::new(), Vec::new());

        let done_child = mk_row(AgentPhase::Completed, "已完成", true);
        render_child_row(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &done_child,
            icons,
            ox,
            ay,
            cw,
            40.0,
            true,
            true,
            0,
            1.0,
            true,
            &DARK_PALETTE,
        );
        let done_hits: Vec<_> = texts.iter().filter(|t| t.text == "已完成").collect();
        assert_eq!(done_hits.len(), 1);
        assert!((done_hits[0].x - os.status_x).abs() < 0.5);
        assert!(!texts.iter().any(|t| t.y >= ay + 20.0));

        texts.clear();
        let active_child = mk_row(AgentPhase::Running, "执行 cargo test", true);
        render_child_row(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &active_child,
            icons,
            ox,
            ay,
            cw,
            40.0,
            true,
            true,
            0,
            1.0,
            true,
            &DARK_PALETTE,
        );
        assert!(texts.iter().any(|t| t.text == "执行 cargo test"
            && (t.x - os.title_x).abs() < 0.5
            && (t.y - (ay + 22.0)).abs() < 0.5));

        texts.clear();
        let orphan = mk_row(AgentPhase::Running, "执行中", true);
        render_orphan_row(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &orphan,
            icons,
            ox,
            ay,
            cw,
            40.0,
            true,
            0,
            1.0,
            true,
            &DARK_PALETTE,
        );
        assert!(!texts.iter().any(|t| t.y >= ay + 20.0));

        texts.clear();
        let dup_parent = AgentGroupView {
            id: "p1".into(),
            raw_status: "执行中".into(),
            parent: mk_row(AgentPhase::Running, "执行中", false),
            collapsed_phase: AgentPhase::Running,
            waiting_for_subagents: false,
            is_orphan: false,
            subagents: Vec::new(),
        };
        super::super::render_parent_row(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &dup_parent,
            icons,
            ox,
            ay,
            cw,
            ox + 120.0,
            true,
            false,
            0,
            0,
            1.0,
            true,
            &DARK_PALETTE,
        );
        assert!(!texts.iter().any(|t| t.y >= ay + 25.0));

        texts.clear();
        let wait_parent = AgentGroupView {
            id: "p2".into(),
            raw_status: "等待子任务".into(),
            parent: mk_row(AgentPhase::Waiting, "等待子任务", false),
            collapsed_phase: AgentPhase::Waiting,
            waiting_for_subagents: true,
            is_orphan: false,
            subagents: Vec::new(),
        };
        super::super::render_parent_row(
            &mut pm.as_mut(),
            &mut texts,
            &mut hits,
            &wait_parent,
            icons,
            ox,
            ay,
            cw,
            ox + 120.0,
            true,
            false,
            0,
            0,
            1.0,
            true,
            &DARK_PALETTE,
        );
        assert!(texts.iter().any(|t| t.text == "等待子任务"
            && (t.x - op.title_x).abs() < 0.5
            && (t.y - (ay + 27.0)).abs() < 0.5));
        Ok(())
    }
}
