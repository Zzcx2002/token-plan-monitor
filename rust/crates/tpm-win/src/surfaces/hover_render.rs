#![forbid(unsafe_code)]

//! Agent footer row helper & tests extracted from `hover_preview.rs` (`<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use super::{hex_rgb, hex_rgba, TextRow};
use crate::main_window::controls::format_tokens_compact;
use crate::render::canvas::fill_rounded_rect;
use crate::render::icons::{draw_phase_icon, PhaseIconKind};
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_agent_row(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    renderer: &super::SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    pf: f32,
    pad_dp: f32,
    w_dp: f32,
    cy_dp: f32,
    s: f32,
) {
    let active_agents: Vec<_> = state
        .agents
        .iter()
        .filter(|a| a.phase != AgentPhase::Idle)
        .collect();
    let Some(a) = active_agents.first() else {
        return;
    };
    let (kind, col) = match a.phase {
        AgentPhase::Waiting => (
            PhaseIconKind::Waiting,
            hex_rgba(pal.status_waiting_dot, 255),
        ),
        AgentPhase::WaitingApproval => (
            PhaseIconKind::WaitingApproval,
            hex_rgba(pal.status_warning_dot, 255),
        ),
        AgentPhase::Running => (PhaseIconKind::Running, hex_rgba(pal.status_info_dot, 255)),
        AgentPhase::Completed => (PhaseIconKind::Completed, hex_rgba(pal.status_ok_dot, 255)),
        AgentPhase::Idle => (PhaseIconKind::Idle, hex_rgba(pal.status_muted_dot, 255)),
    };
    fill_rounded_rect(
        view,
        pf + pad_dp * s,
        pf + cy_dp * s,
        (w_dp - pad_dp * 2.0) * s,
        20.0 * s,
        5.0 * s,
        hex_rgba(pal.hud_slot, 255),
    );
    draw_phase_icon(
        view,
        pf + (pad_dp + 9.0) * s,
        pf + (cy_dp + 10.0) * s,
        9.0 * s,
        kind,
        col,
        hex_rgba(pal.hud_slot, 255),
    );
    let pdp = pf / s;
    draw_resolved_icon_dp(
        view,
        renderer.icons,
        IconRef::resolve(&a.brand_id),
        pdp + pad_dp + 17.0,
        pdp + cy_dp + 4.0,
        12.0,
        s,
        is_dark,
    );
    let orca_reserve = if a.is_orca { 15.0 } else { 0.0 };
    if a.is_orca {
        if let Some(oid) = tpm_core::presentation::brand::canonical_brand_icon_id("orca") {
            let ox = w_dp - pad_dp - 15.0;
            renderer.icons.draw_into(
                view,
                oid,
                is_dark,
                pf + ox * s,
                pf + (cy_dp + 5.0) * s,
                10.0 * s,
            );
        }
    }
    let tx = pad_dp + 33.0;
    let tw = (w_dp - pad_dp - tx - 4.0 - orca_reserve).max(40.0);
    text_items.push((
        crate::main_window::controls::fit_dp(
            &format!(
                "Agent：{}（共 {}）",
                a.title,
                active_agents.len() + state.agent_overflow
            ),
            tw,
            10.5,
        ),
        tx,
        cy_dp + 3.0,
        tw,
        TextRole::Body,
        10.5,
        hex_rgb(pal.text_secondary),
    ));
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_plan_accounts(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    renderer: &super::SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    pf: f32,
    pad_dp: f32,
    w_dp: f32,
    cy_dp: &mut f32,
    s: f32,
) {
    use tpm_core::presentation::{display_remaining, headroom_level};
    let (text_rgb, sec_rgb, muted_rgb) = (
        hex_rgb(pal.text),
        hex_rgb(pal.text_secondary),
        hex_rgb(pal.muted),
    );
    for acc in state.accounts.iter().take(4) {
        let two_row = w_dp < 290.0;
        let rh_dp = if two_row { 38.0 } else { 28.0 };
        crate::render::canvas::draw_card(
            view,
            pf + pad_dp * s,
            pf + *cy_dp * s,
            (w_dp - pad_dp * 2.0) * s,
            rh_dp * s,
            6.0 * s,
            hex_rgba(pal.hud_slot, 255),
            hex_rgba(pal.border_subtle, 255),
        );
        let pdp = pf / s;
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::resolve(&acc.brand_id),
            pdp + pad_dp + 6.0,
            pdp + *cy_dp + 6.0,
            15.0,
            s,
            is_dark,
        );
        let wq = acc.windows.first();
        let used = wq.map(|x| x.used_percent).unwrap_or(0.0);
        let thresh = wq.map(|x| x.threshold_percent).unwrap_or(10.0);
        let rem = display_remaining(used);
        let lvl = headroom_level(
            used,
            &acc.tone,
            wq.map(|x| x.risk.as_str()).unwrap_or(""),
            thresh,
        );
        let right_label = if let Some(err) = acc.last_error.as_deref() {
            format!("异常 · {}", err.chars().take(6).collect::<String>())
        } else if acc.is_stale {
            format!("{rem:.0}% · 旧")
        } else if let Some(x) = wq {
            if let Some(w2) = acc.windows.get(1) {
                let rem2 = display_remaining(w2.used_percent);
                format!("{rem:.0}% / {rem2:.0}%")
            } else {
                let clean_r = super::card_chrome::normalize_reset_label(&x.reset_label);
                if clean_r.is_empty() {
                    format!("{rem:.0}%")
                } else {
                    format!("{rem:.0}% · {clean_r}")
                }
            }
        } else {
            format!("{rem:.0}%")
        };
        let right_w = (crate::main_window::controls::estimate_text_width_dp(&right_label, 10.0)
            + 10.0)
            .clamp(48.0, 112.0);
        let name_w = (w_dp - pad_dp * 2.0 - 26.0 - right_w - 42.0).clamp(88.0, 112.0);
        let (bar_x, bar_y, bar_w) = if two_row {
            (
                pad_dp + 6.0,
                *cy_dp + 27.0,
                (w_dp - pad_dp * 2.0 - 12.0).max(36.0),
            )
        } else {
            let bx = pad_dp + 26.0 + name_w + 6.0;
            (
                bx,
                *cy_dp + 11.0,
                (w_dp - pad_dp - right_w - 10.0 - bx).max(36.0),
            )
        };
        crate::render::canvas::draw_progress_bar(
            view,
            pf + bar_x * s,
            pf + bar_y * s,
            bar_w * s,
            5.0 * s,
            rem,
            thresh,
            lvl,
            pal,
        );
        text_items.push((
            crate::main_window::controls::fit_dp(&acc.name, name_w, 11.0),
            pad_dp + 26.0,
            *cy_dp + 6.0,
            name_w,
            TextRole::BodyBold,
            11.0,
            text_rgb,
        ));
        let right_col = if acc.last_error.is_some() {
            hex_rgb(pal.error)
        } else if acc.is_stale {
            hex_rgb(pal.warning)
        } else {
            sec_rgb
        };
        let r_fit = crate::main_window::controls::fit_dp(&right_label, right_w, 10.0);
        let (rx, rmw) = super::trailing_text_x(
            renderer.dwrite.as_ref(),
            &r_fit,
            TextRole::Numeric,
            10.0,
            right_w,
            20.0,
            s,
            w_dp - pad_dp - 4.0,
        );
        text_items.push((
            r_fit,
            rx,
            *cy_dp + 6.0,
            rmw,
            TextRole::Numeric,
            10.0,
            right_col,
        ));
        *cy_dp += if two_row { 44.0 } else { 34.0 };
    }
    if state.accounts.len() > 4 {
        text_items.push((
            format!("+{} 个套餐账号", state.accounts.len() - 4),
            pad_dp,
            *cy_dp - 2.0,
            w_dp - pad_dp * 2.0,
            TextRole::Body,
            10.0,
            muted_rgb,
        ));
        *cy_dp += 16.0;
    }
}

#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_metered_section(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    renderer: &super::SharedRenderer,
    pal: &SemanticPalette,
    is_dark: bool,
    pf: f32,
    pad_dp: f32,
    w_dp: f32,
    cy_dp: &mut f32,
    s: f32,
) {
    let sec_rgb = hex_rgb(pal.text_secondary);
    let muted_rgb = hex_rgb(pal.muted);
    let m = &state.metered;
    let cost_str = super::format_cost(&m.currency_symbol, m.today_cost, m.is_estimated);
    text_items.push((
        format!(
            "今日按量：{cost_str} · {} Token",
            format_tokens_compact(m.today_tokens)
        ),
        pad_dp,
        *cy_dp + 2.0,
        w_dp - pad_dp * 2.0,
        TextRole::Numeric,
        11.0,
        sec_rgb,
    ));
    *cy_dp += 20.0;
    let pdp = pf / s;
    for ma in m.accounts.iter().take(3) {
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::resolve(&ma.brand_id),
            pdp + pad_dp + 4.0,
            pdp + *cy_dp + 2.0,
            12.0,
            s,
            is_dark,
        );
        let mut detail = super::format_cost(&m.currency_symbol, ma.today_cost, ma.is_estimated);
        if let Some(pts) = ma.points_balance {
            detail.push_str(&format!(" · {} 积分", pts.round_dp(0)));
        } else if let Some(bal) = ma.balance {
            detail.push_str(&format!(
                " · 余额 {}",
                super::format_cost(&m.currency_symbol, bal, false)
            ));
        }
        let col = if ma.balance_alert {
            hex_rgb(pal.warning)
        } else {
            muted_rgb
        };
        let avail_row = (w_dp - pad_dp - 20.0 - 8.0).max(120.0);
        let raw_det_w = crate::main_window::controls::estimate_text_width_dp(&detail, 10.0) + 4.0;
        let det_w = raw_det_w.clamp(48.0, (avail_row * 0.56).max(64.0));
        let name_w = (avail_row - det_w - 8.0).max(64.0);
        text_items.push((
            crate::main_window::controls::fit_dp(&ma.name, name_w, 10.0),
            pad_dp + 20.0,
            *cy_dp,
            name_w,
            TextRole::Body,
            10.0,
            sec_rgb,
        ));
        let det_fit = crate::main_window::controls::fit_dp(&detail, det_w, 10.0);
        let (dx, dmw) = super::trailing_text_x(
            renderer.dwrite.as_ref(),
            &det_fit,
            TextRole::Numeric,
            10.0,
            det_w,
            20.0,
            s,
            w_dp - 8.0,
        );
        text_items.push((det_fit, dx, *cy_dp, dmw, TextRole::Numeric, 10.0, col));
        *cy_dp += 18.0;
    }
    *cy_dp += 4.0;
}

#[cfg(test)]
mod tests {
    use super::super::hover_preview::{compute_hover_geometry, HoverPreviewSurface};
    use super::super::SharedRenderer;
    use crate::state::fixture_view_state;

    #[test]
    fn hover_preview_clamps_flips_and_releases_on_hide() -> Result<(), String> {
        let _guard = crate::win32_sys::metrics::GUI_METRICS_TEST_LOCK
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let pos_flip =
            compute_hover_geometry((100, 10, 484, 150), (304, 160), (0, 0, 1920, 1040), 10);
        assert_eq!(pos_flip.1, 160);
        let pos_clamp =
            compute_hover_geometry((0, 900, 100, 1000), (304, 160), (0, 0, 1920, 1040), 10);
        assert!(pos_clamp.0 >= 8);

        let renderer = SharedRenderer::new();
        let state = fixture_view_state(false, false);
        let mut preview = HoverPreviewSurface::new(false)?;
        assert!(!preview.backing_allocated());
        preview.show_for_anchor((500, 500, 884, 668), (0, 0, 1920, 1040), &state, &renderer)?;
        assert!(preview.is_visible());
        assert!(preview.backing_allocated());
        preview.hide();
        assert!(!preview.is_visible());
        assert!(!preview.backing_allocated());
        Ok(())
    }
}
