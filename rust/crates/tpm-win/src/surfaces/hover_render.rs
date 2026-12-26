#![forbid(unsafe_code)]

//! Agent footer row helper & tests extracted from `hover_preview.rs` (`<= 600 LOC`).

use tiny_skia::{Color, PixmapMut};
use tpm_core::presentation::{resolve_palette, SemanticPalette};

use super::layered_shadow::{
    draw_layered_shadow, pad_px as shadow_pad_px, popup_shadow_spec, window_pos_from_content,
    ShadowSpec, POPUP_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, trailing_text_x,
    SharedRenderer, SurfaceBacking, TextRow,
};
use crate::main_window::controls::format_tokens_compact;
use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::{fill_v_grad_rrect, stroke_top_rim};
use crate::render::icons::{draw_bot_glyph, draw_phase_icon};
use crate::render::layout_kit::{
    draw_bordered_rounded_rect, draw_resolved_icon_dp, phase_visual, IconRef,
};
use crate::state::{AgentPhase, ViewState};
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;
use crate::win32_sys::window_proc_nc::{set_layered_hit_pad, LayeredHitPad};

#[allow(clippy::too_many_arguments)]
pub(super) fn render_hover_frame_opacity(
    win: &Win32Window,
    backing: &mut SurfaceBacking,
    present_pos: (i32, i32),
    scale: f64,
    width_dp: f64,
    height_dp: f64,
    radius_dp: f64,
    opacity: u8,
    state: &ViewState,
    renderer: &SharedRenderer,
) -> Result<(), String> {
    let is_dark = state.effective_is_dark();
    let pal = resolve_palette(is_dark);
    let s = scale as f32;
    let w_dp = width_dp as f32;
    let cw = dp_to_px(width_dp, scale) as u32;
    let ch = dp_to_px(height_dp, scale) as u32;
    let pad = shadow_pad_px(POPUP_SHADOW_PAD_DP, scale);
    let pf = pad as f32;
    let pdp = pf / s;
    let w = cw + (pad as u32) * 2;
    let h = ch + (pad as u32) * 2;
    let radius = (radius_dp as f32) * s;
    set_layered_hit_pad(
        win.hwnd_key(),
        Some(LayeredHitPad {
            pad_px: pad,
            radius_px: radius,
        }),
    );
    backing.with_single_buffer(
        w,
        h,
        |mut view| {
            clear_active_rect(&mut view, w, h);
            draw_layered_shadow(
                &mut view,
                cw,
                ch,
                pad,
                radius,
                s,
                if is_dark {
                    ShadowSpec {
                        y_off_dp: 3.0,
                        max_alpha: 0.28,
                    }
                } else {
                    popup_shadow_spec(false)
                },
            );
            fill_v_grad_rrect(
                &mut view,
                [pf, pf, cw as f32, ch as f32, radius],
                hex_rgba(pal.card_top, 255),
                hex_rgba(pal.card_bottom, 255),
            );
            stroke_rounded_rect(
                &mut view,
                pf + 0.5,
                pf + 0.5,
                cw as f32 - 1.0,
                ch as f32 - 1.0,
                (radius - 0.5).max(0.0),
                1.0,
                hex_rgba(pal.border, 255),
            );
            stroke_top_rim(
                &mut view,
                pf,
                pf + 0.5,
                cw as f32,
                radius,
                Color::from_rgba8(255, 255, 255, if is_dark { 26 } else { 220 }),
            );
            let mut text_items: Vec<TextRow> = Vec::new();
            let (text_rgb, muted_rgb, pad_dp) = (hex_rgb(pal.text), hex_rgb(pal.muted), 12.0_f32);
            draw_app_icon(
                &mut view,
                pf + 12.0 * s,
                pf + 11.0 * s,
                14.0 * s,
                AppIconStatus::Ok,
            );
            text_items.push((
                "配额预览".to_string(),
                32.0,
                10.0,
                120.0,
                TextRole::BodyBold,
                12.0,
                text_rgb,
            ));
            let upd_w =
                crate::main_window::controls::estimate_text_width_dp(&state.updated_label, 11.0)
                    .clamp(28.0, 110.0);
            let upd_fit = crate::main_window::controls::fit_dp(&state.updated_label, upd_w, 11.0);
            let (ux, umw) = trailing_text_x(
                renderer.dwrite.as_ref(),
                &upd_fit,
                TextRole::Body,
                11.0,
                upd_w,
                20.0,
                s,
                w_dp - pad_dp,
            );
            text_items.push((upd_fit, ux, 11.0, umw, TextRole::Body, 11.0, muted_rgb));
            let mut cy_dp = 34.0_f32;
            if state.accounts.is_empty() && !state.metered.enabled && state.agents.is_empty() {
                let msg = if state.is_refreshing {
                    "正在拉取配额与用量…"
                } else {
                    "暂未配置套餐或按量账号"
                };
                text_items.push((
                    msg.to_string(),
                    pad_dp,
                    cy_dp + 6.0,
                    w_dp - pad_dp * 2.0,
                    TextRole::Body,
                    11.0,
                    muted_rgb,
                ));
                cy_dp += 30.0;
            } else if state.accounts.is_empty() {
                let msg = if state.is_refreshing {
                    "正在加载套餐配额…"
                } else {
                    "暂无套餐账号"
                };
                text_items.push((
                    msg.to_string(),
                    pad_dp,
                    cy_dp + 6.0,
                    w_dp - pad_dp * 2.0,
                    TextRole::Body,
                    11.0,
                    muted_rgb,
                ));
                cy_dp += 30.0;
            } else {
                draw_hover_plan_accounts(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    &mut cy_dp,
                    s,
                );
            }
            if state.metered.enabled {
                draw_hover_metered_section(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    &mut cy_dp,
                    s,
                );
            }
            if state.agent_enabled {
                draw_hover_agent_row(
                    &mut view,
                    &mut text_items,
                    state,
                    renderer,
                    pal,
                    is_dark,
                    pf,
                    pad_dp,
                    w_dp,
                    cy_dp,
                    s,
                );
            }
            for item in &mut text_items {
                item.1 += pdp;
                item.2 += pdp;
            }
            text_items
        },
        |dib, text_items| {
            flush_text_rows_alpha(dib, renderer.dwrite.as_ref(), &text_items, 20.0, 0, s);
        },
    )?;
    backing.present_layered(win, window_pos_from_content(present_pos, pad), opacity)
}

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
        fill_rounded_rect(
            view,
            pf + pad_dp * s,
            pf + *cy_dp * s,
            (w_dp - pad_dp * 2.0) * s,
            rh_dp * s,
            8.0 * s,
            hex_rgba(pal.hud_slot, 255),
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
        let right_label = super::card_render::format_plan_summary(acc, false);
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
            crate::render::layout_kit::format_plus_count(state.accounts.len() - 4, " 个套餐账号"),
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

#[inline(never)]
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
