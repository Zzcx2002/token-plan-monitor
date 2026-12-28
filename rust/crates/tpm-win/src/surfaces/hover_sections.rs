#![forbid(unsafe_code)]

//! Agent footer row and metered section renderers extracted from `hover_render.rs`.

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use super::{hex_rgb, hex_rgba, SharedRenderer, TextRow};
use crate::main_window::controls::format_tokens_compact;
use crate::render::canvas::fill_rounded_rect;
use crate::render::icons::{draw_bot_glyph, draw_phase_icon};
use crate::render::layout_kit::{
    draw_bordered_rounded_rect, draw_resolved_icon_dp, phase_visual, IconRef,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_agent_row(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    renderer: &SharedRenderer,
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
    let pv = phase_visual(a.phase, pal);
    let (kind, col) = (pv.icon, hex_rgba(pv.color_hex, 255));
    fill_rounded_rect(
        view,
        pf + pad_dp * s,
        pf + cy_dp * s,
        (w_dp - pad_dp * 2.0) * s,
        20.0 * s,
        8.0 * s,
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
    let mut right_x = w_dp - pad_dp - 4.0;
    if a.is_orca {
        right_x -= 11.0;
        draw_resolved_icon_dp(
            view,
            renderer.icons,
            IconRef::Brand("orca"),
            pdp + right_x,
            pdp + cy_dp + 5.0,
            10.0,
            s,
            is_dark,
        );
        right_x -= 4.0;
    }
    if a.is_bot && a.phase != AgentPhase::Idle {
        let bw =
            (10.0 + 3.0 + crate::main_window::controls::estimate_text_width_dp("Bot", 10.0) + 9.0)
                .max(36.0);
        right_x -= bw;
        let (fg_rgb, bg_col, br_col) = if is_dark {
            (
                (0x67, 0xE8, 0xF9),
                tiny_skia::Color::from_rgba8(0x15, 0x34, 0x38, 255),
                tiny_skia::Color::from_rgba8(45, 212, 191, 140),
            )
        } else {
            (
                (0x0D, 0x5C, 0x56),
                tiny_skia::Color::from_rgba8(0xE0, 0xF2, 0xF1, 255),
                tiny_skia::Color::from_rgba8(0x0F, 0x76, 0x6E, 255),
            )
        };
        draw_bordered_rounded_rect(
            view,
            pf + right_x * s,
            pf + (cy_dp + 2.0) * s,
            bw * s,
            16.0 * s,
            8.0 * s,
            1.0,
            bg_col,
            br_col,
        );
        draw_bot_glyph(
            view,
            pf + (right_x + 9.0) * s,
            pf + (cy_dp + 10.0) * s,
            10.0 * s,
            tiny_skia::Color::from_rgba8(fg_rgb.0, fg_rgb.1, fg_rgb.2, 255),
        );
        text_items.push((
            "Bot".to_string(),
            right_x + 17.0,
            cy_dp + 3.0,
            bw - 20.0,
            TextRole::BodyBold,
            10.0,
            fg_rgb,
        ));
        right_x -= 4.0;
    }
    let tx = pad_dp + 33.0;
    let tw = (right_x - tx).max(40.0);
    text_items.push((
        crate::main_window::controls::fit_dp(
            &format!(
                "代理：{}（共 {}）",
                tpm_core::presentation::labels::sanitize_display_label(&a.title),
                active_agents.len() + state.agent_overflow
            ),
            tw,
            10.0,
        ),
        tx,
        cy_dp + 3.0,
        tw,
        TextRole::Body,
        10.0,
        hex_rgb(pal.text_secondary),
    ));
}

#[inline(never)]
#[allow(clippy::too_many_arguments)]
pub(super) fn draw_hover_metered_section(
    view: &mut PixmapMut<'_>,
    text_items: &mut Vec<TextRow>,
    state: &ViewState,
    renderer: &SharedRenderer,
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
        let avail_row = (w_dp - pad_dp - 20.0 - pad_dp).max(120.0);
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
            w_dp - pad_dp,
        );
        text_items.push((det_fit, dx, *cy_dp, dmw, TextRole::Numeric, 10.0, col));
        *cy_dp += 18.0;
    }
    *cy_dp += 4.0;
}
