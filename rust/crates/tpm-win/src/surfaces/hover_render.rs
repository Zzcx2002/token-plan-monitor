#![forbid(unsafe_code)]

//! Agent footer row helper & tests extracted from `hover_preview.rs` (`<= 600 LOC`).

use tiny_skia::PixmapMut;
use tpm_core::presentation::SemanticPalette;

use super::hover_sections::{draw_hover_agent_row, draw_hover_metered_section};
use super::layered_shadow::{
    draw_layered_shadow, pad_px as shadow_pad_px, popup_shadow_spec, window_pos_from_content,
    ShadowSpec, POPUP_SHADOW_PAD_DP,
};
use super::{
    clear_active_rect, dp_to_px, flush_text_rows_alpha, hex_rgb, hex_rgba, trailing_text_x,
    SharedRenderer, SurfaceBacking, TextRow,
};
use crate::render::app_icon::{draw_app_icon, AppIconStatus};
use crate::render::canvas::{fill_rounded_rect, stroke_rounded_rect};
use crate::render::gradients::fill_v_grad_rrect;
use crate::render::layout_kit::{draw_resolved_icon_dp, IconRef};
use crate::state::ViewState;
use crate::win32_sys::dwrite::TextRole;
use crate::win32_sys::window::Win32Window;
use crate::win32_sys::window_proc_nc::{set_layered_hit_pad, LayeredHitPad};

/// Compute exact content height (DP) with symmetric `12dp` top and bottom padding.
pub(crate) fn hover_content_height_dp(state: &ViewState, w_dp: f64) -> f64 {
    let mut cy = 34.0_f64;
    if state.accounts.is_empty() {
        cy += 30.0;
    } else {
        let row_step = if w_dp < 290.0 { 44.0 } else { 34.0 };
        cy += state.accounts.len().min(4) as f64 * row_step;
        if state.accounts.len() > 4 {
            cy += 16.0;
        }
    }
    if state.metered.enabled {
        cy += 20.0 + state.metered.accounts.len().min(3) as f64 * 18.0 + 4.0;
    }
    let has_active_agent = crate::state_m3::has_visible_hover_agents(state);
    if has_active_agent {
        cy + 24.0 + 12.0
    } else {
        cy + 6.0
    }
}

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
    let pid = crate::render::palette_presets::palette_id_for_state(state);
    let _palette_guard = crate::render::palette_presets::PaletteFrameGuard::enter(pid);
    let pal = crate::render::palette_presets::resolve_palette_preset(is_dark, pid);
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
                pf,
                pf,
                cw as f32,
                ch as f32,
                radius,
                1.0,
                super::surface_chrome::soft_surface_border(is_dark),
            );
            let mut text_items: Vec<TextRow> = Vec::new();
            let (text_rgb, muted_rgb, pad_dp) = (hex_rgb(pal.text), hex_rgb(pal.muted), 12.0_f32);
            draw_app_icon(
                &mut view,
                pf + 12.0 * s,
                pf + 12.0 * s,
                14.0 * s,
                AppIconStatus::Ok,
            );
            text_items.push((
                "配额预览".to_string(),
                32.0,
                11.0,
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
            text_items.push((upd_fit, ux, 12.0, umw, TextRole::Body, 11.0, muted_rgb));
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
            if crate::state_m3::has_visible_hover_agents(state) {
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
